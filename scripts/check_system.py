"""Check the contents of the signed target files: build type, SELinux, root tools and app signatures.

check_system.py TARGET_FILES_DIR KEYS_DIR AVBTOOL
"""
import base64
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

import check_boot

PUBLIC_KEYS = json.loads((pathlib.Path(__file__).resolve().parent / "public_test_keys.json").read_text())
ROOT_FILES = re.compile(r"(^|/)(su|ksud|magisk\w*|supersu|daemonsu|libmagisk\w*\.so|kernelsu\w*(\.ko|\.apk)|apatch\w*)$", re.I)
ROOT_CONFIG = re.compile(rb"^CONFIG_(KSU|KPM|APATCH)\w*=(y|m)$", re.M)
ROOT_MARKS = (b"KernelSU", b"kernelsu", b"susfs", b"topjohnwu")
DEBUG_FILES = {"adb_keys", "force_debuggable", "adb_debug.prop"}
WEAKENS = re.compile(r"^[^#\n]*?(setenforce\s+0|/sys/fs/selinux/enforce\s+0|echo\s+0\s*>+\s*/sys/fs/selinux/enforce|setprop\s+(ro\.debuggable\s+[\"']?1|"
                     r"ro\.adb\.secure\s+[\"']?0|ro\.secure\s+[\"']?0|service\.adb\.root\s+[\"']?1)|seclabel\s+u:r:su:s0).*$", re.M)
# Test-only domains that LineageOS leaves unprotected in userdebug builds. Never accepted in a user build.
USERDEBUG_PERMISSIVE = {"su", "recovery", "backuptool", "qti-testscripts", "vendor-qti-testscripts", "vendor_pdt_app", "vendor_cta_app",
                        "vendor_logkit_app", "aoncameraservice_app", "vendor_hal_debugutils_default"}
SIGNING_BLOCK = b"APK Sig Block 42"
SCHEMES = {0x7109871A: "v2", 0xF05368C0: "v3", 0x1B93AD61: "v3.1"}


SPACE = " \t\n\v\f\r"


def read_props(path):
    """[(name, value)] as Android's init reads them: spaces around either do not count."""
    lines = [line.strip(SPACE) for line in path.read_bytes().decode("latin-1").split("\n")]
    pairs = [line.split("=", 1) for line in lines if "=" in line and line[0] != "#" and not line.startswith("import ")]
    return [(name.rstrip(SPACE), value.lstrip(SPACE)) for name, value in pairs]


def odd_props(path):
    """Things that could hide a setting from this check."""
    data = path.read_bytes()
    problems = ["has an unreadable character"] if b"\0" in data else []
    for line in data.decode("latin-1").split("\n"):
        words = line.split()
        if words[:1] == ["import"] and words[1:] and not words[1].endswith(".prop"):
            problems.append(f"loads another file, {words[1]}")
    return problems


def prop_files(top):
    return sorted(p for p in top.rglob("*") if p.is_file() and (p.suffix == ".prop" or p.name == "prop.default")
                  and not p.relative_to(top).parts[0] in ("META", "OTA"))


def check_build(top, kind="user"):
    problems = []
    fixed = {"ro.debuggable": "0", "ro.secure": "1", "ro.adb.secure": "1"}
    wanted = {**fixed, "ro.force.debuggable": "0", "service.adb.root": "0", "ro.build.type": kind, "ro.build.tags": "release-keys"}
    seen = {}
    for path in prop_files(top):
        name = path.relative_to(top)
        props = read_props(path)
        problems += [f"{name}: {x}" for x in odd_props(path)]
        for prop, value in props:
            need = wanted.get(re.sub(r"^ro\.\w+\.build\.(type|tags)$", r"ro.build.\1", prop))
            if need and value != need:
                problems.append(f"{name}: {prop} is set to {[value]}, must be {need}")
            if prop in ("persist.sys.usb.config", "sys.usb.config") and "adb" in value.split(","):
                problems.append(f"{name}: USB debugging is on from the start")
        seen.setdefault("RECOVERY" if name.parts[0] == "RECOVERY" else "system", {}).update(props)
    main = dict(read_props(top / "SYSTEM/build.prop"))
    for prop in ("ro.build.type", "ro.build.tags"):
        if main.get(prop) != wanted[prop]:
            problems.append(f"{prop} is {main.get(prop)}, must be {wanted[prop]}")
    problems += [f"{prop} is not set" for prop in fixed if prop not in seen.get("system", {})]
    problems += [f"RECOVERY/RAMDISK/prop.default: {prop} is not set" for prop in fixed if prop not in seen.get("RECOVERY", {})]
    return problems


def check_debugging(top):
    """Files and startup commands that open the phone up, whatever the build says about itself."""
    problems = []
    for path in sorted(top.rglob("*")):
        name = path.relative_to(top)
        if path.name in DEBUG_FILES:
            problems.append(f"debugging file present: {name}")
        if path.suffix in (".rc", ".sh") and path.is_file() and name.parts[0] not in ("META", "OTA"):
            found = WEAKENS.search(path.read_text(errors="replace"))
            if found:
                problems.append(f"{name}: weakens the phone: {found[0].strip()}")
    return problems


def bitmap_size(data, at):
    """Read one of the policy's sets of numbers. Returns (how many are in it, where it ends)."""
    unit, _, nodes = struct.unpack_from("<3I", data, at)
    if unit != 64 or nodes > 4096:
        raise ValueError("bad set")
    at += 12
    return sum(struct.unpack_from("<IQ", data, at + 12 * i)[1].bit_count() for i in range(nodes)), at + 12 * nodes


def count_permissive(data):
    """How many domains a compiled policy leaves unprotected. These sit right after its header."""
    magic, size = struct.unpack_from("<2I", data)
    version, = struct.unpack_from("<I", data, 16)
    if magic != 0xF97CFF8C or data[8:8 + size] != b"SE Linux" or not 24 <= version <= 40:
        raise ValueError("bad header")
    return bitmap_size(data, bitmap_size(data, 32)[1])[0]


def check_compiled_policy(top, kind):
    """The phone loads the compiled policy, so the readable one alone proves nothing."""
    problems = []
    types = {p: set(re.findall(r"^\s*\(type ([^\s)]+)\)", p.read_text(), re.M)) for p in top.glob("*/etc/selinux/*.cil")}
    everything = set().union(*types.values())
    system = set().union(*(t for p, t in types.items() if p.relative_to(top).parts[0] == "SYSTEM"))
    main = sorted(p for p in top.rglob("precompiled_sepolicy") if p.is_file())
    recovery = top / "RECOVERY/RAMDISK/sepolicy"
    if not main or not recovery.is_file():
        problems.append("compiled SELinux policy is missing")
    for path in [*main, *([recovery] if recovery.is_file() else [])]:
        name, data = path.relative_to(top), path.read_bytes()
        try:
            permissive = count_permissive(data)
        except (ValueError, struct.error):
            problems.append(f"{name}: not a compiled SELinux policy")
            continue
        if permissive and kind == "user":
            problems.append(f"{name}: {permissive} permissive rule{'s'[:permissive > 1]}")
        # Recovery's policy is a smaller one. OnePlus's holds 88% of the system types.
        need, allowed = (system, len(system) // 2) if path == recovery else (everything, 0)
        absent = [t for t in need if t.encode() not in data]
        if len(absent) > allowed:
            problems.append(f"{name}: does not contain {len(absent)} of the types in the readable policy")
    for path in main:
        sums = sorted(path.parent.glob("precompiled_sepolicy.*.sha256"))
        if not sums:
            problems.append(f"{path.relative_to(top)}: has no record of what it was compiled from")
        for record in sums:
            part = record.name.split(".")[1]
            source = top / part.split("_sepolicy")[0].replace("plat", "system").upper() / "etc/selinux" / f"{part}.sha256"
            if not source.is_file() or source.read_text().split() != record.read_text().split():
                problems.append(f"{record.relative_to(top)}: was compiled from other policy files")
    return problems


def check_selinux(top, kind="user"):
    problems = check_compiled_policy(top, kind)
    policies = sorted(top.glob("*/**/*.cil"))
    if not policies:
        problems.append("no SELinux policy text found, so permissive rules cannot be ruled out")
    for path in policies:
        if path.name == "userdebug_plat_sepolicy.cil":
            problems.append(f"{path.relative_to(top)}: debug policy present")
        for name in re.findall(r"\(\s*typepermissive\s+([^\s()]+)", re.sub(r";.*", "", path.read_text())):
            if kind == "user" or name not in USERDEBUG_PERMISSIVE:
                problems.append(f"{path.relative_to(top)}: {name} is permissive")
    for path in [*top.glob("*/cmdline"), *top.glob("*/vendor_cmdline"), *top.glob("*/vendor_bootconfig"), top / "META/misc_info.txt"]:
        if path.is_file() and check_boot.turns_selinux_off(path.read_bytes()):
            problems.append(f"{path.relative_to(top)}: turns SELinux off")
    for path in sorted(top.rglob("*mac_permissions.xml")):
        for der in re.findall(r'signature="([0-9a-fA-F]+)"', path.read_text()):
            name = PUBLIC_KEYS["cert_sha256"].get(hashlib.sha256(bytes.fromhex(der)).hexdigest())
            if name:
                problems.append(f"{path.relative_to(top)}: gives rights to public test key {name}")
    return problems


def kernel_config(image):
    start = image.find(b"IKCFG_ST")
    if start < 0:
        return None
    return zlib.decompressobj(31).decompress(image[start + 8:])


def check_kernel(image, va_bits):
    problems = [f"kernel contains {m.decode()}" for m in ROOT_MARKS if m in image]
    config = kernel_config(image)
    if config is None:
        return problems + ["kernel does not include its settings"]
    problems += [f"kernel setting {m[0].decode()}" for m in ROOT_CONFIG.finditer(config)]
    lines = set(config.decode().splitlines())
    if any(check_boot.turns_selinux_off(x.encode()) for x in lines if x.startswith("CONFIG_CMDLINE=")):
        problems.append("the kernel's built-in command line turns SELinux off")
    for wanted in (*([f"CONFIG_ARM64_VA_BITS={va_bits}"] if va_bits else []), "CONFIG_ARM64_4K_PAGES=y", "CONFIG_SECURITY_SELINUX=y",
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


def old_certificates(path):
    """SHA-256 of the certificates in the oldest kind of signature, which is a file inside META-INF."""
    found = set()
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if re.fullmatch(r"META-INF/[^/]+\.(RSA|DSA|EC)", name, re.I):
                text = subprocess.run(["openssl", "pkcs7", "-inform", "DER", "-print_certs"], input=z.read(name), capture_output=True).stdout
                blocks = re.findall(rb"-----BEGIN CERTIFICATE-----(.*?)-----END", text, re.S)
                if not blocks:
                    raise ValueError(f"cannot read {name}")
                found |= {hashlib.sha256(base64.b64decode(b)).hexdigest() for b in blocks}
    return found


def app_certificates(path):
    """SHA-256 of every signing certificate in an APK or APEX, whatever kind of signature it uses."""
    return block_certificates(path) | old_certificates(path)


def block_certificates(path):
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
        except (ValueError, struct.error, StopIteration, zipfile.BadZipFile) as error:
            problems.append(f"{name}: unreadable signature: {error}")
            continue
        tests = certs & PUBLIC_KEYS["cert_sha256"].keys()
        if tests:
            problems.append(f"{name}: signed with public test key {PUBLIC_KEYS['cert_sha256'][min(tests)]}")
        elif file_name in skip:
            if not certs:
                problems.append(f"{name}: has no signature")
            others.append(f"{name} {' '.join(sorted(certs))}")
        elif not certs or not certs <= ours:
            problems.append(f"{name}: not signed by us")
        if path.suffix in (".apex", ".capex"):
            key = apex_payload_key(path, avbtool)
            if key in PUBLIC_KEYS["avb_sha1"]:
                problems.append(f"{name}: contents are signed with public test key {PUBLIC_KEYS['avb_sha1'][key]}")
            elif not key:
                problems.append(f"{name}: contents have no readable signature")
            elif key != our_avb and file_name not in skip:
                problems.append(f"{name}: contents are not signed by us")
    return problems, others


def check_ota_certs(top, keys):
    problems = []
    wanted = cert_sha256(keys / "releasekey.x509.pem")
    stores = sorted(top.rglob("otacerts.zip"))
    if not any("SYSTEM" in p.parts for p in stores):
        problems.append("system has no update certificate")
    if not any("RECOVERY" in p.parts for p in stores):
        problems.append("recovery has no update certificate")
    for path in stores:
        with zipfile.ZipFile(path) as z, tempfile.TemporaryDirectory() as tmp:
            found = {cert_sha256(z.extract(n, tmp)) for n in z.namelist()}
        if found != {wanted}:
            problems.append(f"{path.relative_to(top)}: trusts updates from other keys")
    return problems


def check_rollback_step(top):
    """During an update, a program in odm compares the firmware in both slots. It must exist, be required, and be allowed to read them.
    check_ota.py checks that the finished update asks for it too."""
    problems = []
    if not (top / "ODM/bin/xbl_config_arb_check").is_file():
        problems.append("ODM/bin/xbl_config_arb_check is missing")
    config = top / "META/postinstall_config.txt"
    wanted = {"RUN_POSTINSTALL_odm=true", "POSTINSTALL_PATH_odm=bin/xbl_config_arb_check", "FILESYSTEM_TYPE_odm=erofs", "POSTINSTALL_OPTIONAL_odm=false"}
    if not config.is_file() or not wanted <= set(config.read_text().split()):
        problems.append("META/postinstall_config.txt: does not require the anti-rollback check")
    policy = "\n".join(p.read_text() for p in sorted(top.glob("*/etc/selinux/*.cil")))
    for target, kind, needs in (("block_device", "dir", {"search"}), ("vendor_custom_ab_block_device", "blk_file", {"open", "read"})):
        rules = re.findall(rf"^\s*\(allow postinstall(?:_\d+)? {target}(?:_\d+)? \({kind} \(([^)]*)\)\)\)", policy, re.M)
        if not needs <= set(" ".join(rules).split()):
            problems.append(f"SELinux stops the anti-rollback check from reading the firmware ({target})")
    return problems


def check(top, keys, avbtool, va_bits=48, kind="user"):
    """kind is "userdebug" only for the LineageOS hardware test. Our own build is always "user"."""
    top, keys = pathlib.Path(top), pathlib.Path(keys)
    problems = check_build(top, kind) + check_debugging(top) + check_selinux(top, kind) + check_root(top) + check_ota_certs(top, keys)
    try:
        problems += check_kernel(check_boot.read_kernel(top / "IMAGES/boot.img"), va_bits)
    except (OSError, ValueError, struct.error) as error:
        problems.append(f"cannot read the kernel: {error}")
    problems += check_rollback_step(top)
    signature_problems, others = check_signatures(top, keys, avbtool)
    return problems + signature_problems, others


if __name__ == "__main__":
    found, others = check(*sys.argv[1:4])
    print("\n".join(["Signed by their own maker, review this list:", *others]))
    if found:
        sys.exit("\n".join(found))
    print("System contents OK")
