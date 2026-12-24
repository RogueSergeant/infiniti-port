"""Find modules that depend on something their folder cannot see.

lint_modules.py SOURCE_TREE

A folder with a soong_namespace sees only itself, the namespaces it imports and the root. LineageOS also lets every folder
see the exported ones, so its trees can name modules that GrapheneOS's build will not find. This also finds properties
that only LineageOS's build knows. It reads text, so it reports what it is sure of: a name is a problem when the
module exists, but only out of sight. Names it cannot find anywhere are left to the real build.
"""
import os
import re
import sys
from pathlib import Path

ROOTS = ("device/oneplus", "device/qcom", "hardware/oplus", "hardware/qcom-caf", "hardware/lineage", "hardware/nxp", "vendor")
DEPENDS = re.compile(r"\b(\w*libs|defaults|srcs|generated_headers|generated_sources|\w*header_libs|data|tools|static_executables)"
                     r"\s*:\s*((?:\[[^\]]*\]|select\(.*?\n\s*\}\)|[\s+])+)", re.S)
LINEAGE_ONLY = ("export_cflags",)


def clean(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r'(?m)^((?:[^"\n]|"[^"\n]*")*?)//.*$', r"\1", text)


def files(top):
    for folder, inside, names in os.walk(top):
        inside[:] = sorted(d for d in inside if not d.startswith(".") and not (folder == str(top) and d == "out"))
        if "Android.bp" in names:
            yield Path(folder, "Android.bp")


def without_unset(text, settings):
    """Keep only the default of a select() whose setting no makefile gives a value."""
    def default(match):
        if match[2] in settings:
            return match[0]
        kept = re.search(r"default:\s*(\[[^\]]*\])", match[3])
        return kept[1] if kept else "[]"
    return re.sub(r'select\(soong_config_variable\("([^"]+)", "([^"]+)"\), \{(.*?)\n\s*\}\)', default, text, flags=re.S)


def lint(top):
    settings = {"target_board_platform"}
    for root in ROOTS:
        for path in (top / root).rglob("*.mk"):
            settings |= set(re.findall(r"soong_config_\w+,\s*\w+,\s*(\w+)", path.read_text(errors="replace")))
    texts = {str(p.relative_to(top).parent): without_unset(clean(p.read_text(errors="replace")), settings) for p in files(top)}
    imports = {}
    for folder, text in texts.items():
        found = re.search(r"(?m)^soong_namespace \{(.*?)^\}", text, re.S)
        if found:
            imports[folder] = re.findall(r'"([^"]+)"', found[1])

    def space(folder):
        while folder != "." and folder not in imports:
            folder = str(Path(folder).parent)
        return folder
    problems, uses, where = [], [], {}
    for folder, text in texts.items():
        for block in re.split(r"(?m)^\}\s*$", text):
            name = re.search(r'\bname:\s*"([^"]+)"', block)
            if not name or block.lstrip().startswith("soong_namespace"):
                continue
            where.setdefault(name[1], set()).add(space(folder))
            if not folder.startswith(ROOTS):
                continue
            for word in LINEAGE_ONLY:
                if re.search(rf"\b{word}\s*:", block):
                    problems.append(f"{folder}: {name[1]} uses {word}, which only LineageOS's build has")
            for key, value in DEPENDS.findall(block):
                # "//" + value + ":module" names its folder, which is only known during the build.
                for item in re.findall(r'"([^"]+)"', re.sub(r'\+ ":[^"]*"', "", value)):
                    if key in ("srcs", "data") and not item.startswith((":", "//")):
                        continue
                    uses.append((folder, name[1], item))
    for folder, name, item in uses:
        if item.startswith("//"):
            place, _, module = item[2:].partition(":")
            if place in texts and module and space(place) not in where.get(module.split("{")[0], ()):
                problems.append(f"{folder}: {name} needs {item}, which does not exist")
            continue
        module = item.lstrip(":").split("{")[0].split("#")[0]
        own = space(folder)
        if module in where and not where[module] & {own, ".", *imports.get(own, ())}:
            problems.append(f"{folder}: {name} needs {module}, which is only in {', '.join(sorted(where[module]))}")
    return sorted(set(problems))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    found = lint(Path(sys.argv[1]))
    if found:
        sys.exit("\n".join(found))
