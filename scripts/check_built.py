"""Every driver and device tree in the finished system must be exactly the one from our kernel build.

What Android's build may do to them comes from build/make/core/Makefile and releasetools at GrapheneOS 2026121600:
- system_dlkm drivers are copied unchanged (no strip folder is given for SYSTEM).
- vendor_dlkm and vendor_boot drivers go through `llvm-strip --strip-debug`, which also drops the signature after the end.
  Nothing signs them again. So we run the same tool on our build and compare every byte.
- The .dtb files are joined in name order.
- dtbo.img is copied, and avbtool adds zeros up to a whole block and then its footer.
"""
import pathlib
import re
import struct
import subprocess
import tempfile

import check_boot

COPIED = "SYSTEM_DLKM/lib/modules/"
STRIPPED = ("VENDOR_DLKM/lib/modules/", "VENDOR_BOOT/RAMDISK/lib/modules/")


def find_strip(source):
    """The tool this build used. Android's build writes down its path."""
    source = pathlib.Path(source)
    text = (source / "out/soong/make_vars-infiniti.mk").read_text()
    path = re.search(r"^SOONG_LLVM_STRIP := (\S+)$", text, re.M)
    if not path:
        raise ValueError("make_vars-infiniti.mk does not name llvm-strip")
    return source / path[1]


def strip(tool, path):
    with tempfile.TemporaryDirectory() as folder:
        out = pathlib.Path(folder) / "out.ko"
        subprocess.run([tool, "-o", out, "--strip-debug", path], check=True, capture_output=True)
        return out.read_bytes()


def check_drivers(top, kernel, source):
    built = {p.name: p for p in pathlib.Path(kernel).glob("modules/**/*.ko")}
    problems, wrong, stripped = [], {}, {}
    try:
        tool = find_strip(source)
    except (OSError, ValueError) as error:
        return [f"cannot compare the vendor drivers, which does not mean that they are wrong: {error}"]
    for path in sorted(pathlib.Path(top).rglob("*.ko")):
        name = str(path.relative_to(top))
        folder = name.removesuffix(path.name)
        if folder != COPIED and folder not in STRIPPED:
            problems.append(f"{name}: drivers are not expected here")
            continue
        if path.name not in built:
            problems.append(f"{name}: not in our kernel build")
            continue
        original = built[path.name]
        if folder == COPIED:
            wanted = original.read_bytes()
        else:
            try:
                wanted = stripped[path.name] = stripped.get(path.name) or strip(tool, original)
            except (OSError, subprocess.CalledProcessError) as error:
                return problems + [f"cannot compare the vendor drivers, which does not mean that they are wrong: {error}"]
        wrong[name] = path.read_bytes() != wanted
        if wrong[name]:
            problems.append(f"{name}: not the driver from our kernel build")
    vendor = [bad for name, bad in wrong.items() if not name.startswith(COPIED)]
    if vendor and all(vendor) and sum(wrong.values()) == len(vendor):
        problems.append("Every vendor driver differs and every system_dlkm driver is right. This may be a false alarm: "
                        "the build may change drivers in a way this check does not know. Find out before installing")
    return problems


def without_footer(data):
    """(contents, what avbtool put between them and its own data) or None if there is no footer."""
    if len(data) < 64 or data[-64:-60] != b"AVBf":
        return None
    size, start = struct.unpack_from(">2Q", data, len(data) - 52)
    return data[:size], data[size:start]


def check_trees(images, kernel):
    images, kernel = pathlib.Path(images), pathlib.Path(kernel)
    problems = []
    trees = sorted(kernel.glob("dtb/*.dtb"), key=lambda p: p.name.encode())
    wanted = b"".join(p.read_bytes() for p in trees)
    for name in ("vendor_boot", "boot", "recovery"):
        try:
            tree = check_boot.read((images / f"{name}.img").read_bytes())["tree"]
        except (OSError, ValueError, struct.error) as error:
            problems.append(f"{name}: cannot read its device trees: {error}")
            continue
        # Only vendor_boot must have them. The other two can, in older kinds of startup image.
        if (tree or name == "vendor_boot") and (tree != wanted or not wanted):
            problems.append(f"{name}: not the device trees from our kernel build")
    try:
        shipped = without_footer((images / "dtbo.img").read_bytes())
        ours = (kernel / "dtbo.img").read_bytes()
    except OSError as error:
        return problems + [f"dtbo: cannot read it: {error}"]
    if not shipped:
        problems.append("dtbo: has no verified boot footer")
    elif shipped[0] != (without_footer(ours) or [ours])[0] or any(shipped[1]):
        problems.append("dtbo: not the one from our kernel build")
    return problems


def check(top, kernel, source):
    return check_drivers(top, kernel, source) + check_trees(pathlib.Path(top) / "IMAGES", kernel)
