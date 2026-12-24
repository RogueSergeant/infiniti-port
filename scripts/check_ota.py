"""Check the update package: signatures, hashes, partition list and that it matches the checked images.

check_ota.py OTA.zip IMAGES_DIR RELEASEKEY.x509.pem
check_ota.py --stock payload.bin IMAGES_DIR      check saved OxygenOS images against OnePlus's update file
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

import sparse

BASELINE = json.loads((pathlib.Path(__file__).resolve().parent / "stock_baseline.json").read_text())
DEVICE_NAMES = {"infiniti", "OP60FFL1", "OP611FL1"}


def varint(data, i):
    value = shift = 0
    while True:
        byte = data[i]
        i += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return value, i


def fields(data):
    """Decode one protobuf message into {field number: [values]}."""
    found, i = {}, 0
    while i < len(data):
        tag, i = varint(data, i)
        kind = tag & 7
        if kind == 0:
            value, i = varint(data, i)
        else:
            if kind == 2:
                size, i = varint(data, i)
            elif kind in (1, 5):
                size = {1: 8, 5: 4}[kind]
            else:
                raise ValueError("unreadable update data")
            value, i = data[i:i + size], i + size
            if len(value) != size:
                raise ValueError("truncated update data")
        found.setdefault(tag >> 3, []).append(value)
    return found


def openssl(*args, data=None):
    return subprocess.run(["openssl", *args], input=data, capture_output=True)


def signed_by(cert, digest, blob):
    """True if any signature in a payload signature message is ours."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        (tmp / "key").write_bytes(openssl("x509", "-in", str(cert), "-pubkey", "-noout").stdout)
        (tmp / "digest").write_bytes(digest)
        for item in fields(blob).get(1, []):
            signature = fields(item)
            data = signature[2][0]
            if 3 in signature:
                data = data[:struct.unpack("<I", signature[3][0])[0]]
            (tmp / "sig").write_bytes(data)
            if not openssl("pkeyutl", "-verify", "-pubin", "-inkey", str(tmp / "key"), "-in", str(tmp / "digest"),
                           "-sigfile", str(tmp / "sig"), "-pkeyopt", "digest:sha256").returncode:
                return True
    return False


def check_whole_file(package, cert):
    """Recovery checks a signature stored in the zip comment that covers everything before it."""
    size = package.stat().st_size
    with package.open("rb") as f:
        f.seek(max(0, size - 6))
        start, magic, comment = struct.unpack("<HHH", f.read(6))
        if magic != 0xFFFF or not 6 < start <= comment or comment + 22 > size:
            return ["package has no whole-file signature"]
        f.seek(size - start)
        signature = f.read(start - 6)
        f.seek(0)
        with tempfile.NamedTemporaryFile() as sig:
            sig.write(signature)
            sig.flush()
            verify = subprocess.Popen(["openssl", "cms", "-verify", "-binary", "-inform", "DER", "-in", sig.name, "-content",
                                       "/dev/stdin", "-certfile", str(cert), "-nointern", "-noverify", "-out", "/dev/null"],
                                      stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            left = size - comment - 2
            try:
                while left:
                    data = f.read(min(left, sparse.BLOCK))
                    verify.stdin.write(data)
                    left -= len(data)
                verify.stdin.close()
            except BrokenPipeError:
                pass
            failed = verify.wait()
    return ["package signature is not from our release key"] if failed else []


def check_metadata(z, cert, kind):
    problems = []
    names = z.namelist()
    if len(set(names)) != len(names):
        problems.append("package has duplicate entries")
    if z.read("META-INF/com/android/otacert").strip() != cert.read_bytes().strip():
        problems.append("package names a different certificate")
    meta = dict(line.split("=", 1) for line in z.read("META-INF/com/android/metadata").decode().splitlines() if line)
    if meta.get("ota-type") != "AB":
        problems.append("not an A/B update")
    devices = set(re.split(r"[|,]", meta.get("pre-device", "")))
    if not devices <= DEVICE_NAMES:
        problems.append(f"built for {meta.get('pre-device') or 'an unnamed device'}")
    # LineageOS gives its userdebug builds OnePlus's "user" name, so for those either is right.
    if not any(f":{k}/release-keys" in meta.get("post-build", "") for k in {"user", kind}):
        problems.append(f"not a user/release-keys build: {meta.get('post-build')}")
    for bad in ("ota-wipe", "ota-downgrade", "pre-build", "pre-build-incremental", "spl-downgrade"):
        if bad in meta:
            problems.append(f"unexpected update option {bad}")
    return problems


def read_payload(stream, props, cert):
    """Check hashes and signatures of payload.bin in one pass. Returns (manifest, problems)."""
    problems = []
    head = stream.read(24)
    magic, version, size, signature_size = struct.unpack(">4sQQI", head)
    if (magic, version) != (b"CrAU", 2) or not signature_size:
        return None, ["payload is unsigned or in an unknown format"]
    manifest = stream.read(size)
    whole = hashlib.sha256(head + manifest)
    signed = whole.copy()
    if props.get("METADATA_HASH") != base64.b64encode(whole.digest()).decode() or \
            props.get("METADATA_SIZE") != str(24 + size):
        problems.append("payload metadata hash does not match")
    signature = stream.read(signature_size)
    if not signed_by(cert, whole.digest(), signature):
        problems.append("payload metadata is not signed by our release key")
    whole.update(signature)
    info = fields(manifest)
    left, length = info.get(4, [0])[0], 24 + size + signature_size
    while left:
        data = stream.read(min(left, sparse.BLOCK))
        if not data:
            return info, problems + ["payload is truncated"]
        whole.update(data)
        signed.update(data)
        left -= len(data)
        length += len(data)
    tail = stream.read()
    whole.update(tail)
    length += len(tail)
    if props.get("FILE_HASH") != base64.b64encode(whole.digest()).decode() or props.get("FILE_SIZE") != str(length):
        problems.append("payload hash does not match")
    if not signed_by(cert, signed.digest(), tail):
        problems.append("payload is not signed by our release key")
    return info, problems


def image_problems(part, images):
    name, new = part[1][0].decode(), fields(part[7][0])
    path = pathlib.Path(images) / f"{name}.img"
    if not path.is_file():
        return [f"{name}: no matching image"]
    if sparse.raw_size(path) != new[1][0] or sparse.raw_sha256(path) != new[2][0]:
        return [f"{name}: update differs from the checked image"]
    return []


def runs_rollback_check(part):
    """The update must stop if this program, run from the new odm, finds older firmware in the other slot."""
    return (part.get(2, [0])[-1] == 1 and part.get(3, [b""])[-1] == b"bin/xbl_config_arb_check" and part.get(4, [b""])[-1] == b"erofs"
            and part.get(9, [0])[-1] == 0)


def check_partitions(manifest, images):
    problems, names = [], []
    for item in manifest.get(13, []):
        part = fields(item)
        name = part[1][0].decode()
        names.append(name)
        if 6 in part:
            problems.append(f"{name}: is an incremental update")
        problems += image_problems(part, images)
        if name == "odm" and not runs_rollback_check(part):
            problems.append("odm: does not run the anti-rollback check, or lets the update carry on without it")
    extra = sorted(set(names) - set(BASELINE["our_partitions"]))
    missing = sorted(set(BASELINE["our_partitions"]) - set(names))
    if extra:
        problems.append("unexpected partitions in update: " + ", ".join(extra))
    if missing:
        problems.append("partitions missing from update: " + ", ".join(missing))
    if len(set(names)) != len(names):
        problems.append("a partition is listed twice")
    for group in fields(manifest.get(15, [b""])[0]).get(1, []):
        size = fields(group).get(2, [0])[0]
        if size > BASELINE["super_group_size"]:
            problems.append(f"partition group of {size} bytes is larger than stock")
    return problems


def check_stock(payload, images):
    """Every image in OnePlus's update file must be saved and unchanged, so we can go back."""
    with open(payload, "rb") as f:
        size = struct.unpack(">4sQQI", f.read(24))[2]
        manifest = fields(f.read(size))
    return [p for item in manifest[13] for p in image_problems(fields(item), images)], len(manifest[13])


def check(package, images, cert, kind="user"):
    package, cert = pathlib.Path(package), pathlib.Path(cert)
    problems = check_whole_file(package, cert)
    try:
        with zipfile.ZipFile(package) as z:
            problems += check_metadata(z, cert, kind)
            props = dict(x.split("=", 1) for x in z.read("payload_properties.txt").decode().splitlines() if x)
            with z.open("payload.bin") as stream:
                manifest, found = read_payload(stream, props, cert)
    except (KeyError, zipfile.BadZipFile, struct.error, IndexError, ValueError) as error:
        return problems + [f"unreadable package: {error}"]
    return problems + found + (check_partitions(manifest, images) if manifest else [])


if __name__ == "__main__":
    if sys.argv[1] == "--stock":
        found, count = check_stock(*sys.argv[2:4])
        if found:
            sys.exit("\n".join(found))
        sys.exit(print(f"All {count} OxygenOS images match OnePlus's update file"))
    found = check(*sys.argv[1:4])
    if found:
        sys.exit("\n".join(found))
    print("Update package OK")
