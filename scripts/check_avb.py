"""Check verified boot data and sizes of the final images.

check_avb.py IMAGES_DIR AVBTOOL OUR_KEY.avbpubkey-style-file
"""
import hashlib
import json
import pathlib
import re
import struct
import subprocess
import sys

import sparse

HERE = pathlib.Path(__file__).resolve().parent
BASELINE = json.loads((HERE / "stock_baseline.json").read_text())
PUBLIC_KEYS = json.loads((HERE / "public_test_keys.json").read_text())


def info(avbtool, image):
    result = subprocess.run([sys.executable, avbtool, "info_image", "--image", image], capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"{image.name}: no readable verified boot data")
    text = result.stdout
    head, _, body = text.partition("Descriptors:")
    blocks = re.split(r"^    (?=\S.*descriptor:$)", body, flags=re.M)
    found = {"flags": int(re.search(r"^Flags:\s+(\d+)$", head, re.M)[1]),
             "algorithm": re.search(r"^Algorithm:\s+(\S+)$", head, re.M)[1],
             "key": (re.search(r"^Public key \(sha1\):\s+(\w+)$", head, re.M) or [None, None])[1],
             "covers": {}, "chains": {}}
    for block in blocks:
        name = re.search(r"^\s+Partition Name:\s+(\S+)$", block, re.M)
        if not name:
            continue
        if block.startswith("Chain"):
            found["chains"][name[1]] = (int(re.search(r"Location:\s+(\d+)", block)[1]),
                                        re.search(r"Public key \(sha1\):\s+(\w+)", block)[1])
        else:
            found["covers"][name[1]] = re.search(r"(?:Root Digest|Digest):\s+(\w+)", block)[1]
    return found


def embedded_keys(image):
    """SHA-1 of every verified boot public key stored inside the image itself, before its signature."""
    data = image.read_bytes()
    magic, _, _, size = struct.unpack(">4sIIQ", data[-64:-44])
    if magic != b"AVBf":
        raise ValueError(f"{image.name}: no readable verified boot data")
    data, found = data[:size], set()
    for bits in (2048, 4096, 8192):
        length, at = 8 + bits // 4, data.find(struct.pack(">I", bits))
        while at >= 0:
            blob = data[at:at + length]
            modulus = int.from_bytes(blob[8:8 + bits // 8], "big")
            # The second number is derived from the key, so random data does not match.
            if len(blob) == length and modulus >> (bits - 1) == 1 and \
                    int.from_bytes(blob[4:8], "big") * modulus % 2**32 == 2**32 - 1:
                found.add(hashlib.sha1(blob).hexdigest())
            at = data.find(struct.pack(">I", bits), at + 1)
    return found


def is_pvmfw_exception(name, key):
    """Android's build signs pvmfw with this one public key and its signing tool cannot change that."""
    return name == "pvmfw" and PUBLIC_KEYS["avb_sha1"].get(key) == "testkey_rsa4096"


def known_exceptions(images, avbtool):
    image = pathlib.Path(images) / "pvmfw.img"
    if image.is_file() and is_pvmfw_exception("pvmfw", info(avbtool, image)["key"]):
        return ["pvmfw: outer signature uses Android's public test key (testkey_rsa4096). "
                "The image is protected by its hash in vbmeta_system instead"]
    return []


def check_guest_keys(found, ours):
    """pvmfw only starts protected guests signed with the key stored inside it."""
    problems = [] if ours in found else ["pvmfw: does not contain our key for protected guests"]
    for key in sorted(found - {ours}):
        kind = "a public test key" if key in PUBLIC_KEYS["avb_sha1"] else f"an unknown key {key}"
        problems.append(f"pvmfw: trusts protected guests signed with {kind}")
    return problems


def check(images, avbtool, our_key):
    images = pathlib.Path(images)
    ours = hashlib.sha1(pathlib.Path(our_key).read_bytes()).hexdigest()
    problems = []
    if ours in PUBLIC_KEYS["avb_sha1"]:
        problems.append("our own key is a public test key")
    present = {p.stem: p for p in images.glob("*.img")}
    expected = set(BASELINE["our_partitions"])
    for name in sorted(expected - present.keys()):
        problems.append(f"{name}: image is missing")
    for name in sorted(present.keys() & set(BASELINE["firmware_partitions"])):
        problems.append(f"{name}: firmware image must not be included")
    if expected - present.keys():
        return problems
    details = {}
    for name in sorted(expected):
        try:
            details[name] = info(avbtool, present[name])
        except ValueError as error:
            problems.append(str(error))
    problems += check_sizes({n: sparse.raw_size(present[n]) for n in expected})
    problems += check_layout(details, ours)
    if "pvmfw" in details:
        problems += check_guest_keys(embedded_keys(present["pvmfw"]), ours)
    # avbtool recalculates every hash and signature from the image contents.
    result = subprocess.run([sys.executable, avbtool, "verify_image", "--image", present["vbmeta"],
                             "--follow_chain_partitions"], capture_output=True, text=True)
    if result.returncode:
        problems.append("signature or hash check failed: " + (result.stderr.strip().splitlines() or ["unknown"])[-1])
    return problems


def check_layout(details, ours):
    problems = []
    for name, d in details.items():
        if d["flags"]:
            problems.append(f"{name}: verification flags are {d['flags']}, must be 0")
        if is_pvmfw_exception(name, d["key"]):
            continue  # reported by known_exceptions
        if d["key"] in PUBLIC_KEYS["avb_sha1"]:
            problems.append(f"{name}: signed with a public test key")
        elif d["key"] not in (None, ours):
            problems.append(f"{name}: signed with an unknown key {d['key']}")
    chains = details.get("vbmeta", {}).get("chains", {})
    if {n: c[0] for n, c in chains.items()} != BASELINE["chain_locations"]:
        problems.append(f"vbmeta: chained partitions are {sorted(chains)}, expected {sorted(BASELINE['chain_locations'])}"
                        " with the stock rollback locations")
    problems += [f"{n}: vbmeta trusts a key that is not ours" for n, c in chains.items() if c[1] != ours]
    for name in ["vbmeta", *chains]:
        if details.get(name) and details[name]["algorithm"] != "SHA256_RSA4096":
            problems.append(f"{name}: signature type is {details[name]['algorithm']}, expected SHA256_RSA4096")
    covered = {}
    for name in ("vbmeta", "vbmeta_system", "vbmeta_vendor"):
        covered.update(details.get(name, {}).get("covers", {}))
    for name, d in details.items():
        if name.startswith("vbmeta") or name in chains:
            continue
        if name not in covered:
            problems.append(f"{name}: not covered by any vbmeta")
        elif covered[name] != d["covers"].get(name):
            problems.append(f"{name}: vbmeta holds a different hash")
    return problems


def check_sizes(sizes):
    problems = []
    for name, limit in BASELINE["partition_sizes"].items():
        if name in sizes and sizes[name] > limit:
            problems.append(f"{name}: {sizes[name]} bytes does not fit in {limit}")
    total = sum(sizes.get(n, 0) for n in BASELINE["our_super_partitions"])
    if total > BASELINE["super_group_size"]:
        problems.append(f"system partitions total {total} bytes, limit is {BASELINE['super_group_size']}")
    return problems


if __name__ == "__main__":
    found = check(*sys.argv[1:4])
    if found:
        sys.exit("\n".join(found))
    print("\n".join(f"Known exception: {x}" for x in known_exceptions(*sys.argv[1:3])) or "No exceptions")
    print("Verified boot data and sizes OK")
