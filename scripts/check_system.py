"""Check the contents of the signed target files: build type, SELinux, root tools and app signatures.

check_system.py TARGET_FILES_DIR KEYS_DIR AVBTOOL [VA_BITS]
"""
import collections
import hashlib
import json
import pathlib
import re
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib

PUBLIC_KEYS = json.loads((pathlib.Path(__file__).resolve().parent / "public_test_keys.json").read_text())
ROOT_FILES = re.compile(r"(^|/)(su|ksud|magisk\w*|supersu|daemonsu|libmagisk\w*\.so|kernelsu\w*(\.ko|\.apk)|apatch\w*)$", re.I)
ROOT_CONFIG = re.compile(rb"^CONFIG_(KSU|KPM|APATCH)\w*=(y|m)$", re.M)
ROOT_MARKS = (b"KernelSU", b"kernelsu", b"susfs", b"topjohnwu")
SIGNING_BLOCK = b"APK Sig Block 42"
SCHEMES = {0x7109871A: "v2", 0xF05368C0: "v3", 0x1B93AD61: "v3.1"}


def read_props(path):
    return dict(line.split("=", 1) for line in path.read_text(errors="replace").splitlines()
                if "=" in line and not line.startswith("#"))


def check_build(top):
    problems = []
    props = read_props(top / "SYSTEM/build.prop")
    wanted = {"ro.build.type": "user", "ro.build.tags": "release-keys", "ro.debuggable": "0", "ro.secure": "1"}
    merged = {}
    for path in sorted(top.glob("*/**/build.prop")):
        for name, value in read_props(path).items():
            merged.setdefault(name, set()).add(value)
    for name, value in wanted.items():
        found = merged.get(name, set())
        if name in ("ro.build.type", "ro.build.tags") and props.get(name) != value:
            problems.append(f"{name} is {props.get(name)}, must be {value}")
        elif found - {value}:
            problems.append(f"{name} is set to {sorted(found)}, must be {value}")
    for name, values in merged.items():
        if re.fullmatch(r"ro\.\w+\.build\.(type|tags)", name):
            value = wanted["ro.build." + name.rsplit(".", 1)[1]]
            if values != {value}:
                problems.append(f"{name} is {sorted(values)}, must be {value}")
    return problems


def check_selinux(top):
    problems = []
    policies = sorted(top.glob("*/**/*.cil"))
    if not policies:
        problems.append("no SELinux policy text found, so permissive rules cannot be ruled out")
    for path in policies:
        if path.name == "userdebug_plat_sepolicy.cil":
            problems.append(f"{path.relative_to(top)}: debug policy present")
        for name in re.findall(r"^\s*\(typepermissive (\S+?)\)", path.read_text(), re.M):
            problems.append(f"{path.relative_to(top)}: {name} is permissive")
    for path in [*top.glob("*/cmdline"), *top.glob("*/vendor_cmdline"), *top.glob("*/vendor_bootconfig"), top / "META/misc_info.txt"]:
        if path.is_file() and re.search(r"selinux\s*=\s*[\"']?(permissive|0)", path.read_text(errors="replace")):
            problems.append(f"{path.relative_to(top)}: turns SELinux off")
    return problems


def kernel_config(image):
    start = image.find(b"IKCFG_ST")
    if start < 0:
        return None
    return zlib.decompressobj(31).decompress(image[start + 8:])


def boot_kernel(path):
    return boot_kernel_from(path.read_bytes())


def boot_kernel_from(data):
    if data[:8] != b"ANDROID!" or struct.unpack_from("<I", data, 40)[0] < 3:
        raise ValueError("boot.img is not in the expected format")
    return data[4096:4096 + struct.unpack_from("<I", data, 8)[0]]


def check_kernel(image, va_bits):
    problems = [f"kernel contains {m.decode()}" for m in ROOT_MARKS if m in image]
    config = kernel_config(image)
    if config is None:
        return problems + ["kernel does not include its settings"]
    problems += [f"kernel setting {m[0].decode()}" for m in ROOT_CONFIG.finditer(config)]
    lines = set(config.decode().splitlines())
    for wanted in (f"CONFIG_ARM64_VA_BITS={va_bits}", "CONFIG_ARM64_4K_PAGES=y", "CONFIG_SECURITY_SELINUX=y",
                   "CONFIG_MODVERSIONS=y"):
        if wanted not in lines:
            problems.append(f"kernel lacks {wanted}")
    return problems


def check_root(top):
    return [f"root tool present: {p.relative_to(top)}" for p in sorted(top.rglob("*"))
            if ROOT_FILES.search(str(p.relative_to(top)))]


def chunks(data):
    i = 0
    while i < len(data):
        size, = struct.unpack_from("<I", data, i)
        if i + 4 + size > len(data):
            raise ValueError("damaged signature block")
        yield data[i + 4:i + 4 + size]
        i += 4 + size


def app_certificates(path):
    """SHA-256 of every signing certificate in an APK or APEX, from its v2/v3 signature block."""
    with path.open("rb") as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - 65557))
        tail = f.read()
        end = tail.rfind(b"PK\x05\x06")
        if end < 0:
            raise ValueError("not a zip file")
        directory, = struct.unpack_from("<I", tail, end + 16)
        if directory < 32:
            return set()
        f.seek(directory - 24)
        block_size, magic = struct.unpack("<Q16s", f.read(24))
        if magic != SIGNING_BLOCK:
            return set()
        f.seek(directory - block_size)
        block = f.read(block_size - 24)
    found, i = set(), 0
    while i < len(block):
        length, kind = struct.unpack_from("<QI", block, i)
        value = block[i + 12:i + 8 + length]
        i += 8 + length
        if kind in SCHEMES:
            for signer in chunks(next(chunks(value))):
                _, certificates, *_ = chunks_prefix(next(chunks(signer)), 2)
                found |= {hashlib.sha256(c).hexdigest() for c in chunks(certificates)}
    return found


def chunks_prefix(data, count):
    result, i = [], 0
    for _ in range(count):
        size, = struct.unpack_from("<I", data, i)
        result.append(data[i + 4:i + 4 + size])
        i += 4 + size
    return result


def cert_sha256(path):
    der = subprocess.run(["openssl", "x509", "-in", str(path), "-outform", "DER"], check=True, capture_output=True).stdout
    return hashlib.sha256(der).hexdigest()


def presigned(top):
    names = set()
    for listing, field in (("apkcerts.txt", "certificate"), ("apexkeys.txt", "container_certificate")):
        for line in (top / "META" / listing).read_text().splitlines():
            entry = dict(re.findall(r'(\w+)="([^"]*)"', line))
            if entry.get(field) in ("PRESIGNED", "EXTERNAL"):
                names.add(entry["name"])
    return names


def apex_payload_key(path, avbtool):
    with zipfile.ZipFile(path) as z, tempfile.TemporaryDirectory() as tmp:
        if "original_apex" in z.namelist():
            return apex_payload_key(z.extract("original_apex", tmp), avbtool)
        if "apex_payload.img" not in z.namelist():
            return None
        image = z.extract("apex_payload.img", tmp)
        text = subprocess.run([sys.executable, avbtool, "info_image", "--image", image], capture_output=True, text=True).stdout
    match = re.search(r"^Public key \(sha1\):\s+(\w+)$", text, re.M)
    return match and match[1]


def check_signatures(top, keys, avbtool):
    """Every app and module must be signed by us, except those the build marks as already signed by their maker."""
    problems, others = [], []
    ours = {cert_sha256(p) for p in keys.glob("*.x509.pem")}
    our_avb = hashlib.sha1((keys / "avb_pkmd.bin").read_bytes()).hexdigest()
    if ours & PUBLIC_KEYS["cert_sha256"].keys():
        problems.append("one of our certificates is a public test key")
    skip = presigned(top)
    apps = sorted(p for p in top.rglob("*") if p.suffix in (".apk", ".apex", ".capex") and p.is_file())
    if not apps:
        problems.append("no apps found")
    for path in apps:
        name = str(path.relative_to(top))
        file_name = path.name.replace(".capex", ".apex")
        try:
            certs = app_certificates(path)
        except (ValueError, struct.error, StopIteration) as error:
            problems.append(f"{name}: unreadable signature: {error}")
            continue
        tests = certs & PUBLIC_KEYS["cert_sha256"].keys()
        if tests:
            problems.append(f"{name}: signed with public test key {PUBLIC_KEYS['cert_sha256'][min(tests)]}")
        elif file_name in skip:
            others.append(f"{name} {' '.join(sorted(certs)) or 'older signature type'}")
            continue
        elif not certs or not certs <= ours:
            problems.append(f"{name}: not signed by us")
        if path.suffix in (".apex", ".capex"):
            key = apex_payload_key(path, avbtool)
            if key != our_avb:
                problems.append(f"{name}: contents are not signed by us")
    return problems, others


def check_ota_certs(top, keys):
    problems = []
    wanted = cert_sha256(keys / "releasekey.x509.pem")
    stores = sorted(top.rglob("otacerts.zip"))
    if not any("SYSTEM" in p.parts for p in stores):
        problems.append("system has no update certificate")
    for path in stores:
        with zipfile.ZipFile(path) as z, tempfile.TemporaryDirectory() as tmp:
            found = {cert_sha256(z.extract(n, tmp)) for n in z.namelist()}
        if found != {wanted}:
            problems.append(f"{path.relative_to(top)}: trusts updates from other keys")
    return problems


def check(top, keys, avbtool, va_bits=48):
    top, keys = pathlib.Path(top), pathlib.Path(keys)
    problems = check_build(top) + check_selinux(top) + check_root(top) + check_ota_certs(top, keys)
    problems += check_kernel(boot_kernel(top / "IMAGES/boot.img"), va_bits)
    signature_problems, others = check_signatures(top, keys, avbtool)
    return problems + signature_problems, others


if __name__ == "__main__":
    found, others = check(*sys.argv[1:])
    print("\n".join(["Signed by their own maker, review this list:", *others]))
    if found:
        sys.exit("\n".join(found))
    print("System contents OK")
