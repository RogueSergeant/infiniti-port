"""Compile the phone's complete SELinux policy, neverallow rules included, without an Android build.

usage: lint_policy.py SOURCE_TREE CHECKPOLICY [--variant user|userdebug]
SOURCE_TREE needs system/sepolicy, device/qcom, hardware/oplus, hardware/qcom-caf/common and the patched
device trees. CHECKPOLICY is built from external/selinux of the same release.
"""
import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ORDER = """flagging_macros security_classes initial_sids access_vectors global_macros neverallow_macros mls_macros
mls_decl mls policy_capabilities te_macros ioctl_defines ioctl_macros nlmsg_defines nlmsg_macros attributes *.te roles_decl roles
users initial_sid_contexts fs_use genfs_contexts port_contexts""".split()
SCOPES = ["SYSTEM_EXT_PUBLIC_SEPOLICY_DIRS", "SYSTEM_EXT_PRIVATE_SEPOLICY_DIRS", "PRODUCT_PUBLIC_SEPOLICY_DIRS",
          "PRODUCT_PRIVATE_SEPOLICY_DIRS", "BOARD_VENDOR_SEPOLICY_DIRS"]
CONTEXTS = ["file_contexts", "property_contexts", "service_contexts", "vndservice_contexts", "hwservice_contexts",
            "seapp_contexts"]
# Flags that release configuration "cur" leaves off at tag 2026121600. The others system/sepolicy names are on.
FLAGS_OFF = {"RELEASE_AVF_ENABLE_MICROFUCHSIA", "RELEASE_BLUETOOTH_SOCKET_SERVICE",
             "RELEASE_SEPOLICY_RESTRICT_KERNEL_KEYRING_SEARCH", "RELEASE_UNLOCKED_STORAGE_API"}
COMMON = "device/oneplus/sm8850-common/BoardConfigCommon.mk"


def policy_dirs(root, variant):
    """Ask make, so that the lint uses the same directories as the build."""
    lines = (root / COMMON).read_text().splitlines()
    wanted = [x for x in lines if "SEPOLICY" in x or "sepolicy" in x]
    text = "\n".join([f"TOP := {root}", "TARGET_BOARD_PLATFORM := canoe", f"TARGET_BUILD_VARIANT := {variant}",
                      "COMMON_PATH := device/oneplus/sm8850-common", *wanted,
                      *(f"$(info {s}=$({s}))" for s in SCOPES), "all:", "\t@:"])
    with tempfile.NamedTemporaryFile("w", suffix=".mk") as f:
        f.write(text + "\n")
        f.flush()
        out = subprocess.run(["make", "-f", f.name], cwd=root, check=True, capture_output=True, text=True).stdout
    found = dict(x.split("=", 1) for x in out.splitlines() if "=" in x)
    return ["system/sepolicy/public", "system/sepolicy/private", "system/sepolicy/vendor", "system/sepolicy/flagging",
            *dict.fromkeys(d for s in SCOPES for d in found[s].split())]


def rank(name):
    key = "*.te" if name.endswith(".te") else name
    return ORDER.index(key) if key in ORDER else None


def sources(root, dirs):
    files = [f for d in dirs if (root / d).is_dir() for f in sorted((root / d).iterdir()) if rank(f.name) is not None]
    return sorted(files, key=lambda f: rank(f.name))


def build_flags(root):
    names = set()
    for f in [*(root / "system/sepolicy").rglob("Android.bp")]:
        names |= set(re.findall(r'"(RELEASE_\w+)"', f.read_text()))
    return sorted(names)


def expand(files, root, variant, recovery=False, api="202504"):
    normal = "false" if recovery else "true"
    defines = {"mls_num_sens": 1, "mls_num_cats": 1024, "target_arch": "arm64", "target_with_asan": "false",
               "target_with_dexpreopt": "true", "target_with_native_coverage": "false", "target_build_variant": variant,
               "is_cts": "false", "target_full_treble": normal, "target_compatible_property": normal,
               "target_treble_sysprop_neverallow": normal, "target_enforce_sysprop_owner": normal,
               "target_exclude_build_test": "false", "target_requires_insecure_execmem_for_swiftshader": "false",
               "target_enforce_debugfs_restriction": "true", "target_recovery": "true" if recovery else "false",
               "target_restricts_ashmem_usage": "false", "target_board_api_level": api}
    defines |= {"target_flag_" + n: "false" if n in FLAGS_OFF else "true" for n in build_flags(root)}
    with tempfile.TemporaryDirectory() as tmp:
        newline = Path(tmp) / "newline"
        newline.write_text("\n")
        inputs = [x for f in files for x in (f, newline)]
        return subprocess.run(["m4", *(f"-D{k}={v}" for k, v in defines.items()), "-s", *inputs],
                              check=True, capture_output=True, text=True).stdout


def permissive(conf):
    return sorted(set(re.findall(r"^\s*permissive\s+([\w-]+)\s*;", conf, re.M)))


def uncomment(line):
    return re.split(r"(?:^|\s)#", line)[0]


def undeclared(conf, files):
    """Labels in context files whose type the policy never declares."""
    types = set(re.findall(r"^\s*type\s+([\w.-]+)\s*[,;]", conf, re.M))
    bad = []
    for f in files:
        for n, line in enumerate(f.read_text().splitlines(), 1):
            line = uncomment(line)
            used = re.findall(r"u:object_r:([\w.-]+):s0", line) + re.findall(r"\b(?:domain|type)=([\w-]+)", line)
            bad += [f"{f}:{n}: {t}" for t in used if t not in types]
    return bad


def duplicates(files):
    """The same path, property or service labelled twice in different ways."""
    seen, bad = {}, []
    for f in files:
        if f.name == "seapp_contexts":
            continue
        for line in f.read_text().splitlines():
            words = uncomment(line).split()
            if len(words) < 2:
                continue
            key = (f.name, *words[:-1]) if f.name == "file_contexts" else (f.name, words[0])
            label = words[-1] if f.name == "file_contexts" else words[1]
            if seen.setdefault(key, label) != label:
                bad.append(f"{f}: {words[0]}: {seen[key]} and {label}")
    return bad


def compile_policy(conf, checkpolicy):
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "policy.conf"
        source.write_text(conf)
        run = subprocess.run([checkpolicy, "-M", "-c", "30", "-o", Path(tmp) / "policy", source],
                             capture_output=True, text=True)
    return [] if run.returncode == 0 else (run.stderr + run.stdout).strip().splitlines()


def lint(root, checkpolicy, variant="user"):
    dirs = policy_dirs(root, variant)
    files = sources(root, dirs)
    contexts = [f for d in dirs if not d.startswith("system/sepolicy") for n in CONTEXTS if (f := root / d / n).is_file()]
    problems = duplicates(contexts)
    for name, recovery in (("system", False), ("recovery", True)):
        conf = expand(files, root, variant, recovery)
        found = [f"permissive: {d}" for d in permissive(conf) if variant == "user" or d != "su"]
        found += undeclared(conf, contexts) + compile_policy(conf, checkpolicy)
        problems += [f"{name}: {p}" for p in found]
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("checkpolicy", type=Path)
    parser.add_argument("--variant", choices=["user", "userdebug"], default="user")
    args = parser.parse_args()
    problems = lint(args.root.resolve(), args.checkpolicy.resolve(), args.variant)
    print("\n".join(problems) or "ok")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
