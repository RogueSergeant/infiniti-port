"""Check that every HAL a manifest offers is known to a framework matrix.

HALs only recovery uses (fastboot) are never in those matrices, so leave them out.

lint_vintf.py SOURCE_TREE MANIFEST.xml...
"""
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

LEVEL = 202504
EXTRA = "device/oneplus/sm8850-common/common.mk"
VARIABLE = "DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE"


def matrices(root):
    """The platform matrices from our level upwards, then the ones the product adds."""
    found = []
    for path in (root / "hardware/interfaces/compatibility_matrices").glob("compatibility_matrix.2*.xml"):
        level = int(path.name.split(".")[1])
        if level >= LEVEL:
            found.append((level, path))
    found = [p for _, p in sorted(found)]
    block = re.search(VARIABLE + r" \+?=((?:[^\n]*\\\n)*[^\n]*)", (root / EXTRA).read_text())
    return found + [root / x for x in block[1].replace("\\", " ").split()]


def hal_names(path):
    """Every (package, interface, instance, version) in a manifest or matrix. Instances may be patterns."""
    found = []
    for hal in ET.parse(path).getroot().iter("hal"):
        package, kind = (hal.findtext("name") or "").strip(), hal.get("format", "hidl")
        versions = [v.text.strip() for v in hal.findall("version")] or ["1"]
        for interface in hal.findall("interface"):
            for node in interface:
                if node.tag in ("instance", "regex-instance"):
                    found.append((kind, package, (interface.findtext("name") or "").strip(), node.text.strip(), node.tag, versions,
                                  hal.get("updatable-via-apex")))
        for node in hal.findall("fqname"):
            name = node.text.strip()
            version, _, rest = name.rpartition("::")
            interface, _, instance = rest.partition("/")
            found.append((kind, package, interface, instance, "instance", [version.strip("@")] if version else versions, None))
    return found


def major(kind, version):
    return version.split(".")[0] if kind == "hidl" else ""


def spans(kind, offered, allowed):
    """HIDL needs a listed major version and a minor in range. AIDL versions may be newer than the matrix."""
    if kind != "hidl":
        return True
    for item in allowed:
        big, _, small = item.partition(".")
        low = int(small.split("-")[0])
        for version in offered:
            if version.split(".")[0] == big and int(version.split(".")[1]) >= low:
                return True
    return False


def matches(offer, rule):
    kind, package, interface, instance, _, versions, _ = offer
    r_kind, r_package, r_interface, r_instance, r_tag, r_versions, _ = rule
    same = instance == r_instance if r_tag == "instance" else re.fullmatch(r_instance, instance)
    return bool((kind, package, interface) == (r_kind, r_package, r_interface) and same and spans(kind, versions, r_versions))


def lint(rules, manifests):
    problems, seen = [], {}
    for path in manifests:
        for offer in hal_names(path):
            label = f"{offer[1]}::{offer[2]}/{offer[3]}"
            key = (offer[0], label, *(major(offer[0], v) for v in offer[5]))
            if key in seen:
                problems.append(f"{label}: offered by {seen[key].name} and {path.name}")
            seen[key] = path
            if not any(matches(offer, rule) for rule in rules):
                problems.append(f"{label}: {path.name}: not in any framework matrix")
    return problems


def main(argv):
    root = Path(argv[0])
    files = [Path(p) for p in argv[1:]]
    rules = [rule for path in matrices(root) for rule in hal_names(path)]
    problems = lint(rules, files)
    print("\n".join(problems) or f"ok ({len(files)} manifests)")
    return bool(problems)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1:]))
