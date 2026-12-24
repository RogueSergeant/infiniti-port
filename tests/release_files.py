"""Small stand-ins for build results, signed with throwaway keys made when the tests run."""
import base64
import hashlib
import json
import pathlib
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

AVBTOOL_COMMIT = "b590cd64c679d376121d8a50471a72fa81791100"
AVBTOOL_SHA256 = "5698656733ef5077d62ee30395b5ad34295a0f170fb1ba570026c760ead83782"
KEY_NAMES = ("bluetooth", "gmscompat_lib", "media", "networkstack", "nfc", "platform", "releasekey", "sdk_sandbox", "shared")
RELEASE = "6.12.81-android16-test"
PASSPHRASE = "throwaway test passphrase"
CHAINS = {"boot": 4, "dtbo": 3, "recovery": 1, "vbmeta_system": 2, "vbmeta_vendor": 5}


def run(*args, **options):
    return subprocess.run([str(a) for a in args], check=True, capture_output=True, **options).stdout


def get_avbtool():
    path = ROOT / "work" / "avbtool.py"
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != AVBTOOL_SHA256:
        url = f"https://raw.githubusercontent.com/GrapheneOS/platform_external_avb/{AVBTOOL_COMMIT}/avbtool.py"
        data = urllib.request.urlopen(url, timeout=60).read()
        assert hashlib.sha256(data).hexdigest() == AVBTOOL_SHA256
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    return path


def make_plain_keys(folder, avbtool):
    """One RSA key used for everything, to keep tests quick."""
    folder.mkdir()
    run("openssl", "genrsa", "-out", folder / "avb.pem", "4096")
    run(sys.executable, avbtool, "extract_public_key", "--key", folder / "avb.pem", "--output", folder / "avb_pkmd.bin")
    for name in KEY_NAMES:
        run("openssl", "req", "-new", "-x509", "-key", folder / "avb.pem", "-subj", f"/CN=test {name}/",
            "-out", folder / f"{name}.x509.pem")
    return folder


# ELF drivers

def section_header(name, kind, offset, size, link=0, entry=0):
    return struct.pack("<IIQQQQIIQQ", name, kind, 0, 0, offset, size, link, 0, 1, entry)


def make_module(name, needs=(), depends="", release=RELEASE, crcs=None, weak=(), long_versions=None):
    crcs = crcs or {}
    strings, symbols = b"\0", bytes(24)
    for symbol in [*needs, *weak]:
        symbols += struct.pack("<IBBHQQ", len(strings), (2 if symbol in weak else 1) << 4, 0, 0, 0, 0)
        strings += symbol.encode() + b"\0"
    modinfo = f"name={name}\0depends={depends}\0vermagic={release} SMP preempt mod_unload modversions aarch64\0".encode()
    versions = b"".join(struct.pack("<Q56s", crc, s.encode()) for s, crc in crcs.items())
    contents = [("", 0, b"", 0), (".modinfo", 1, modinfo, 0), ("__versions", 1, versions, 0),
                (".symtab", 2, symbols, 4), (".strtab", 3, strings, 0)]
    if long_versions:
        contents.append(("__version_ext_names", 1, b"".join(n.encode() + b"\0" for n in long_versions), 0))
        contents.append(("__version_ext_crcs", 1, struct.pack(f"<{len(long_versions)}I", *long_versions.values()), 0))
    names = b"\0" + b"".join(c[0].encode() + b"\0" for c in contents[1:]) + b".shstrtab\0"
    contents.append((".shstrtab", 3, names, 0))
    body, headers = b"", b""
    for label, kind, data, link in contents:
        at = names.index(b"\0" + label.encode() + b"\0") + 1 if label else 0
        headers += section_header(at, kind, 64 + len(body), len(data), link)
        body += data
    head = struct.pack("<16sHHIQQQIHHHHHH", b"\x7fELF\x02\x01\x01", 1, 183, 1, 0, 0, 64 + len(body), 0, 64, 0, 0, 64,
                       len(contents), len(contents) - 1)
    return head + body + headers


def make_kernel(folder):
    (folder / "modules").mkdir(parents=True)
    (folder / "kernel.release").write_text(RELEASE + "\n")
    (folder / "Module.symvers").write_text("0x00000011\tprintk\tvmlinux\tEXPORT_SYMBOL\t\n0x00000022\tbus_read\tbus\tEXPORT_SYMBOL\t\n")
    drivers = {"bus.ko": make_module("bus", ["printk"], crcs={"printk": 0x11}),
               "touch-panel.ko": make_module("touch_panel", ["printk", "bus_read"], "bus", crcs={"printk": 0x11, "bus_read": 0x22})}
    for name, data in drivers.items():
        (folder / "modules" / name).write_bytes(data)
    lists = {"system_dlkm": ["bus.ko"], "vendor_dlkm": ["touch-panel.ko"], "vendor_boot": ["bus.ko"],
             "recovery": ["bus.ko", "touch-panel.ko"]}
    for place, names in lists.items():
        (folder / f"modules.load.{place}").write_text("\n".join(names) + "\n")
    return folder


def make_image(va_bits=48, extra=b"", config=""):
    text = (f"CONFIG_ARM64_VA_BITS={va_bits}\nCONFIG_ARM64_4K_PAGES=y\nCONFIG_SECURITY_SELINUX=y\n"
            f"CONFIG_MODVERSIONS=y\n{config}")
    packer = zlib.compressobj(wbits=31)
    return b"Image" + extra + b"IKCFG_ST" + packer.compress(text.encode()) + packer.flush() + b"IKCFG_ED"


def make_boot(kernel):
    head = b"ANDROID!" + struct.pack("<8I", len(kernel), 0, 0, 1584, 0, 0, 0, 0) + struct.pack("<I", 4)
    head = head[:40] + struct.pack("<I", 4)
    data = head.ljust(4096, b"\0") + kernel
    return data + bytes(-len(data) % 4096)


# Verified boot images

def make_images(folder, keys, avbtool, kernel=None, flags=0, chains=None, pvmfw_signer=None, guest_key=None):
    folder.mkdir(parents=True)
    key, public = keys / "avb.pem", keys / "avb_pkmd.bin"
    sign = ["--key", key, "--algorithm", "SHA256_RSA4096"]

    def avb(*args):
        run(sys.executable, avbtool, *args)

    contents = {"boot": make_boot(kernel or make_image())}
    for name in ("dtbo", "recovery", "init_boot", "vendor_boot", "pvmfw"):
        contents[name] = hashlib.sha256(name.encode()).digest() * 256
    contents["pvmfw"] += (guest_key or public).read_bytes() + b"end"
    pvmfw_sign = ["--key", pvmfw_signer, "--algorithm", "SHA256_RSA4096"] if pvmfw_signer else []
    for name, data in contents.items():
        (folder / f"{name}.img").write_bytes(data)
        avb("add_hash_footer", "--image", folder / f"{name}.img", "--partition_name", name, "--partition_size", 1 << 20,
            *(sign if name in CHAINS else pvmfw_sign if name == "pvmfw" else []))
    trees = ("system", "system_ext", "product", "odm", "vendor", "system_dlkm", "vendor_dlkm")
    for name in trees:
        (folder / f"{name}.img").write_bytes(hashlib.sha256(name.encode()).digest() * 256)
        avb("add_hashtree_footer", "--image", folder / f"{name}.img", "--partition_name", name, "--partition_size", 1 << 20,
            "--do_not_generate_fec", "--hash_algorithm", "sha256")

    def include(*names):
        return [a for n in names for a in ("--include_descriptors_from_image", folder / f"{n}.img")]

    avb("make_vbmeta_image", "--output", folder / "vbmeta_system.img", *sign, "--padding_size", 4096,
        *include("system", "system_ext", "product", "pvmfw"))
    avb("make_vbmeta_image", "--output", folder / "vbmeta_vendor.img", *sign, "--padding_size", 4096, *include("odm", "vendor"))
    chain = [a for n, at in (chains or CHAINS).items() for a in ("--chain_partition", f"{n}:{at}:{public}")]
    avb("make_vbmeta_image", "--output", folder / "vbmeta.img", *sign, "--padding_size", 4096, "--flags", flags, *chain,
        *include("init_boot", "vendor_boot", "system_dlkm", "vendor_dlkm"))
    return folder


# Update package

def number(value):
    out = b""
    while value > 127:
        out += bytes([value & 127 | 128])
        value >>= 7
    return out + bytes([value])


def field(tag, value):
    if isinstance(value, int):
        return number(tag << 3) + number(value)
    return number(tag << 3 | 2) + number(len(value)) + value


def signature_message(digest, key):
    data = subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", str(key), "-pkeyopt", "digest:sha256"], input=digest,
                          check=True, capture_output=True).stdout
    return field(1, field(2, data) + number(3 << 3 | 5) + struct.pack("<I", len(data)))


def make_ota(path, images, keys, skip=(), extra_images=(), metadata=None, incremental=(), payload_key=None, zip_keys=None,
             cert="releasekey", damage=None):
    key = keys / "avb.pem"
    payload_key = payload_key or key
    parts = b""
    names = sorted(p.stem for p in images.glob("*.img") if p.stem not in skip)
    for name in [*names, *extra_images]:
        data = (images / f"{name}.img").read_bytes() if name in names else b"firmware"
        part = field(1, name.encode()) + field(7, field(1, len(data)) + field(2, hashlib.sha256(data).digest()))
        parts += field(13, part + (field(6, field(1, 1)) if name in incremental else b""))
    body = b"compressed system data" * 100
    signature_size = len(signature_message(bytes(32), payload_key))
    manifest = field(3, 4096) + field(4, len(body)) + field(5, signature_size) + parts
    head = struct.pack(">4sQQI", b"CrAU", 2, len(manifest), signature_size)
    first = head + manifest
    payload = first + signature_message(hashlib.sha256(first).digest(), payload_key) + body
    payload += signature_message(hashlib.sha256(first + body).digest(), payload_key)
    props = {"FILE_HASH": base64.b64encode(hashlib.sha256(payload).digest()).decode(), "FILE_SIZE": len(payload),
             "METADATA_HASH": base64.b64encode(hashlib.sha256(first).digest()).decode(), "METADATA_SIZE": len(first)}
    if damage == "payload":
        payload = payload.replace(b"compressed", b"Compressed", 1)
    meta = {"ota-type": "AB", "pre-device": "OP611FL1", "post-build": "OnePlus/infiniti/infiniti:17/X/1:user/release-keys"}
    meta.update(metadata or {})
    plain = path.with_suffix(".plain")
    with zipfile.ZipFile(plain, "w") as z:
        z.writestr("payload.bin", payload)
        z.writestr("payload_properties.txt", "".join(f"{k}={v}\n" for k, v in props.items()))
        z.writestr("META-INF/com/android/metadata", "".join(f"{k}={v}\n" for k, v in meta.items()))
        z.write(keys / f"{cert}.x509.pem", "META-INF/com/android/otacert")
    data = plain.read_bytes()[:-2]
    plain.write_bytes(data)
    signer = zip_keys or keys
    signature = run("openssl", "cms", "-sign", "-binary", "-noattr", "-nosmimecap", "-outform", "DER", "-md", "sha256",
                    "-in", plain, "-signer", signer / "releasekey.x509.pem", "-inkey", signer / "avb.pem")
    size = len(signature) + 6
    path.write_bytes(data + struct.pack("<H", size) + signature + struct.pack("<HHH", size, 0xFFFF, size))
    if damage == "zip":
        whole = path.read_bytes()
        path.write_bytes(whole.replace(b"payload_properties", b"payload_propertieS", 1))
    plain.unlink()
    return path


# Apps and system files

def sized(data):
    return struct.pack("<I", len(data)) + data


def make_app(path, cert_pem, files=None):
    """An app whose signature block names the given certificate, laid out like a real v3 signature."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in (files or {"classes.dex": b"dex"}).items():
            z.writestr(name, data)
    if cert_pem is None:
        return path
    der = run("openssl", "x509", "-in", cert_pem, "-outform", "DER")
    signer = sized(sized(b"") + sized(sized(der))) + sized(b"") + sized(b"")
    value = sized(sized(signer))
    pair = struct.pack("<QI", len(value) + 4, 0xF05368C0) + value
    size = struct.pack("<Q", len(pair) + 24)
    block = size + pair + size + b"APK Sig Block 42"
    data = path.read_bytes()
    end = data.rindex(b"PK\x05\x06")
    start, = struct.unpack_from("<I", data, end + 16)
    footer = data[end:end + 16] + struct.pack("<I", start + len(block)) + data[end + 20:]
    path.write_bytes(data[:start] + block + data[start:end] + footer)
    return path


def make_target_files(top, keys, images, kernel, avbtool):
    def write(name, text):
        (top / name).parent.mkdir(parents=True, exist_ok=True)
        (top / name).write_text(text)

    top.mkdir()
    shutil.copytree(images, top / "IMAGES")
    write("SYSTEM/build.prop", "ro.build.type=user\nro.build.tags=release-keys\nro.debuggable=0\nro.secure=1\n"
                               "ro.system.build.type=user\nro.system.build.tags=release-keys\n")
    write("VENDOR/build.prop", "ro.vendor.build.type=user\nro.vendor.build.tags=release-keys\n")
    write("SYSTEM/etc/selinux/plat_sepolicy.cil", "(type init)\n(typeattribute domain)\n")
    write("VENDOR_BOOT/vendor_bootconfig", "androidboot.hardware=qcom\n")
    write("META/misc_info.txt", "avb_enable=true\n")
    write("META/apkcerts.txt", 'name="App.apk" certificate="build/make/target/product/security/platform.x509.pem" private_key="x"\n'
                               'name="Vanadium.apk" certificate="PRESIGNED" private_key=""\n')
    write("META/apexkeys.txt", 'name="com.android.wifi.apex" public_key="a" private_key="b" container_certificate="c.x509.pem" '
                               'container_private_key="c.pk8" partition="system"\n')
    make_app(top / "SYSTEM/app/App/App.apk", keys / "platform.x509.pem")
    make_app(top / "PRODUCT/app/Vanadium/Vanadium.apk", None)
    payload = top.parent / "apex_payload.img"
    payload.write_bytes(bytes(4096))
    run(sys.executable, avbtool, "add_hashtree_footer", "--image", payload, "--partition_name", "wifi", "--partition_size", 1 << 20,
        "--do_not_generate_fec", "--key", keys / "avb.pem", "--algorithm", "SHA256_RSA4096", "--hash_algorithm", "sha256")
    make_app(top / "SYSTEM/apex/com.android.wifi.apex", keys / "releasekey.x509.pem", {"apex_payload.img": payload.read_bytes()})
    (top / "SYSTEM/etc/security").mkdir()
    with zipfile.ZipFile(top / "SYSTEM/etc/security/otacerts.zip", "w") as z:
        z.write(keys / "releasekey.x509.pem", "releasekey.x509.pem")
    for folder, lists in (("SYSTEM_DLKM", {"modules.load": "system_dlkm"}), ("VENDOR_DLKM", {"modules.load": "vendor_dlkm"}),
                          ("VENDOR_BOOT/RAMDISK", {"modules.load": "vendor_boot", "modules.load.recovery": "recovery"})):
        target = top / folder / "lib/modules"
        target.mkdir(parents=True)
        for name, place in lists.items():
            names = (kernel / f"modules.load.{place}").read_text()
            (target / name).write_text(names)
            for driver in names.split():
                shutil.copy(kernel / "modules" / driver, target / driver)
    return top


def make_lineage_lists(folder, kernel):
    folder.mkdir()
    for ours, theirs in (("vendor_dlkm", ""), ("vendor_boot", ".vendor_boot"), ("recovery", ".recovery")):
        shutil.copy(kernel / f"modules.load.{ours}", folder / f"modules.load{theirs}")
    return folder
