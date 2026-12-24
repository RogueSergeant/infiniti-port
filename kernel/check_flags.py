"""Check the kernel's flag bits and SELinux types against GrapheneOS userspace.

Usage: check_flags.py KERNEL_TREE SELinuxFlags.java SEPOLICY_TREE
"""
import pathlib
import re
import sys

FLAG_COUNT = 11
TYPE_COUNT = 9
NOT_PLATFORM = {"microdroid", "prebuilts", "tests", "vendor"}


def bit(expression):
    expression = expression.strip().strip("()").replace(" ", "")
    m = re.fullmatch(r"1(?:<<(\d+))?", expression)
    if not m:
        raise ValueError(f"unexpected flag value: {expression}")
    return int(m[1] or 0)


def kernel_flags(objsec):
    flags = {n: bit(v) for n, v in re.findall(r"^#define TSEC_FLAG_(\w+) (\(.*\))$", objsec, re.M)}
    macros = {n: set(re.findall(r"TSEC_\w+", body)) for n, body in
              re.findall(r"^#define (TSEC_ALL_\w+) \(\\\n((?:.*\\\n)*)0\)$", objsec, re.M)}
    accepted = set(macros.get("TSEC_ALL_FLAGS", ()))
    if "TSEC_ALL_DENY_EXECUTE_FLAGS" in accepted:
        accepted |= macros["TSEC_ALL_DENY_EXECUTE_FLAGS"]
    accepted = {n.removeprefix("TSEC_FLAG_") for n in accepted if n.startswith("TSEC_FLAG_")}
    return flags, accepted


def java_flags(java):
    return {n: bit(v) for n, v in re.findall(r"public static final long (\w+) = (1|\(1 << \d+\));", java)}


def kernel_types(selinuxfs, security):
    looked_up = re.findall(r"^\tRESOLVE_TYPE\((\w+)\);$", selinuxfs, re.M)
    struct = re.search(r"^struct context_types \{\n(.*?)^\};", security, re.M | re.S)
    stored = re.findall(r"\bu32 (\w+);", struct[1]) if struct else []
    return looked_up, stored


def policy_types(root):
    root = pathlib.Path(root)
    files = [f for f in root.rglob("*.te") if f.relative_to(root).parts[0] not in NOT_PLATFORM]
    return {t for f in files for t in re.findall(r"^\s*type (\w+)\s*[,;]", f.read_text(), re.M)}


def problems(objsec, java, selinuxfs, security, policy):
    found = []
    kernel, accepted = kernel_flags(objsec)
    userspace = java_flags(java)
    if len(kernel) != FLAG_COUNT:
        found.append(f"kernel has {len(kernel)} flags, wanted {FLAG_COUNT}")
    for name in sorted(kernel.keys() | userspace.keys()):
        if kernel.get(name) != userspace.get(name):
            found.append(f"{name}: kernel bit {kernel.get(name)}, userspace bit {userspace.get(name)}")
    if accepted != set(kernel):
        found.append(f"TSEC_ALL_FLAGS differs from the defined flags: {sorted(accepted ^ set(kernel))}")
    looked_up, stored = kernel_types(selinuxfs, security)
    if len(looked_up) != TYPE_COUNT or sorted(looked_up) != sorted(stored):
        found.append(f"types looked up {sorted(looked_up)} differ from types stored {sorted(stored)}")
    found += [f"type {t} is not in the policy" for t in looked_up if t not in policy]
    return found


def main():
    tree, java, sepolicy = map(pathlib.Path, sys.argv[1:])
    selinux = tree / "security/selinux"
    found = problems((selinux / "include/objsec.h").read_text(), java.read_text(),
                     (selinux / "selinuxfs.c").read_text(), (selinux / "include/security.h").read_text(),
                     policy_types(sepolicy))
    if found:
        sys.exit("\n".join(found))
    print(f"{FLAG_COUNT} flags and {TYPE_COUNT} types match")


if __name__ == "__main__":
    main()
