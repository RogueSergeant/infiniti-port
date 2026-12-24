"""Read the startup images themselves: which kernel they carry and which start options they set.

check_boot.py IMAGES_DIR KERNEL_IMAGE    every kernel inside must be exactly this file
"""
import hashlib
import pathlib
import re
import struct
import subprocess
import sys
import zlib

PAGE = 4096
LZ4 = (b"\x02\x21\x4c\x18", b"\x04\x22\x4d\x18")
# A dot before the word means a different setting, such as "audit.enforcing".
SELINUX_OFF = re.compile(rb"(?<![\w.])(androidboot\.selinux\s*=\s*[\"']?permissive|(enforcing|selinux)\s*=\s*[\"']?0)")
BUILD_KIND = re.compile(rb"(?<![\w.])buildvariant\s*=\s*[\"']?(\w+)")


def sections(data, start, page, sizes):
    """Cut out parts that each begin on a new page."""
    found = []
    for size in sizes:
        if start + size > len(data):
            raise ValueError("startup image is cut short")
        found.append(data[start:start + size])
        start += (size + page - 1) // page * page
    return found


def text(data, start, size):
    return data[start:start + size].split(b"\0")[0]


def read(data):
    """{kernel, options, tree} from a boot, init_boot, recovery or vendor_boot image."""
    if len(data) < PAGE:
        raise ValueError("not a startup image")
    if data[:8] == b"VNDRBOOT":
        version, page = struct.unpack_from("<2I", data, 8)
        ramdisk, = struct.unpack_from("<I", data, 24)
        header, tree = struct.unpack_from("<2I", data, 2096)
        if version not in (3, 4) or page not in (2048, PAGE, 16384) or header != {3: 2112, 4: 2128}[version]:
            raise ValueError("unknown vendor_boot layout")
        table, _, _, config = struct.unpack_from("<4I", data, 2112) if version == 4 else (0, 0, 0, 0)
        parts = sections(data, (header + page - 1) // page * page, page, (ramdisk, tree, table, config))
        return {"kernel": b"", "options": [text(data, 28, 2048), parts[3]], "tree": parts[1]}
    if data[:8] != b"ANDROID!":
        raise ValueError("not a startup image")
    version, = struct.unpack_from("<I", data, 40)
    if version in (3, 4):
        kernel, ramdisk, _, header = struct.unpack_from("<4I", data, 8)
        if header != {3: 1580, 4: 1584}[version]:
            raise ValueError("damaged startup image header")
        parts = sections(data, PAGE, PAGE, (kernel, ramdisk))
        return {"kernel": parts[0], "options": [text(data, 44, 1536)], "tree": b""}
    if version > 2:
        raise ValueError(f"unknown startup image version {version}")
    kernel, _, ramdisk, _, second, _, _, page = struct.unpack_from("<8I", data, 8)
    if page not in (2048, PAGE, 8192, 16384):
        raise ValueError("damaged startup image header")
    dtbo, = struct.unpack_from("<I", data, 1632) if version else (0,)
    tree, = struct.unpack_from("<I", data, 1648) if version == 2 else (0,)
    parts = sections(data, page, page, (kernel, ramdisk, second, dtbo, tree))
    return {"kernel": parts[0], "options": [text(data, 64, 512), text(data, 608, 1024)], "tree": parts[4]}


def unpack_kernel(data):
    if data[:2] == b"\x1f\x8b":
        try:
            unpacker = zlib.decompressobj(31)
            data = unpacker.decompress(data)
            if not unpacker.eof:
                raise ValueError("damaged compressed kernel: cut short")
        except zlib.error as error:
            raise ValueError(f"damaged compressed kernel: {error}") from error
    elif data[:4] in LZ4:
        result = subprocess.run(["lz4", "-dc"], input=data, capture_output=True)
        if result.returncode:
            raise ValueError("damaged compressed kernel")
        data = result.stdout
    if data[56:60] != b"ARMd":
        raise ValueError("no readable arm64 kernel")
    return data


def read_kernel(path):
    return unpack_kernel(read(pathlib.Path(path).read_bytes())["kernel"])


def turns_selinux_off(data):
    return bool(SELINUX_OFF.search(data))


def check_kernels(images, wanted):
    """boot must hold exactly the kernel we built. recovery normally shares it, but may carry its own copy."""
    problems = []
    data = pathlib.Path(wanted).read_bytes()
    if data[56:60] != b"ARMd":
        return ["the kernel build's Image is not an arm64 kernel"]
    wanted = hashlib.sha256(data).digest()
    for name in ("boot", "recovery", "init_boot"):
        try:
            kernel = read((pathlib.Path(images) / f"{name}.img").read_bytes())["kernel"]
            if not kernel and name != "boot":
                continue
            if hashlib.sha256(unpack_kernel(kernel)).digest() != wanted:
                problems.append(f"{name}: holds a different kernel from the one we built")
        except (OSError, ValueError, struct.error) as error:
            problems.append(f"{name}: cannot read its kernel: {error}")
    return problems


def check_options(images, kind="user"):
    problems = []
    for name in ("boot", "init_boot", "recovery", "vendor_boot"):
        try:
            found = read((pathlib.Path(images) / f"{name}.img").read_bytes())
        except (OSError, ValueError, struct.error) as error:
            problems.append(f"{name}: cannot read its start options: {error}")
            continue
        for data in (*found["options"], found["tree"]):
            if turns_selinux_off(data):
                problems.append(f"{name}: start options turn SELinux off")
            problems += [f"{name}: start options say this is a {k.decode()} build" for k in BUILD_KIND.findall(data) if k.decode() != kind]
    dtbo = pathlib.Path(images) / "dtbo.img"
    if dtbo.is_file() and turns_selinux_off(dtbo.read_bytes()):
        problems.append("dtbo: start options turn SELinux off")
    return problems


if __name__ == "__main__":
    found = check_kernels(*sys.argv[1:3]) + check_options(sys.argv[1])
    if found:
        sys.exit("\n".join(found))
    print("Startup images OK")
