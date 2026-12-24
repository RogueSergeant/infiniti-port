import shutil
import struct

import pytest

import release_files as rf
import check_avb
import sparse


@pytest.fixture
def images(good, tmp_path):
    shutil.copytree(good / "images", tmp_path / "images")
    return tmp_path / "images"


def problems(images, avbtool, keys):
    return "\n".join(check_avb.check(images, avbtool, keys / "avb_pkmd.bin"))


def make_sparse(raw):
    """Raw blocks, a filled block and a skipped block, as Android's tools write them."""
    blocks = [raw[i:i + 4096] for i in range(0, len(raw), 4096)]
    chunks = b""
    for block in blocks:
        if block == bytes(4096):
            chunks += struct.pack("<HHII", 0xCAC3, 0, 1, 12)
        elif block == block[:4] * 1024:
            chunks += struct.pack("<HHII", 0xCAC2, 0, 1, 16) + block[:4]
        else:
            chunks += struct.pack("<HHII", 0xCAC1, 0, 1, 12 + 4096) + block
    return struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, 4096, len(blocks), len(blocks), 0) + chunks


def test_sparse_images_read_like_raw_ones(tmp_path):
    raw = b"data" + b"x" * 4092 + b"\1\2\3\4" * 1024 + bytes(4096)
    (tmp_path / "raw").write_bytes(raw)
    (tmp_path / "sparse").write_bytes(make_sparse(raw))
    assert sparse.raw_size(tmp_path / "sparse") == len(raw)
    assert sparse.raw_sha256(tmp_path / "sparse") == sparse.raw_sha256(tmp_path / "raw")
    (tmp_path / "cut").write_bytes(make_sparse(raw)[:2000])
    with pytest.raises((ValueError, struct.error)):
        sparse.raw_sha256(tmp_path / "cut")


def test_good_images_pass(images, avbtool, keys):
    assert problems(images, avbtool, keys) == ""


def test_info_reads_chains_and_flags(images, avbtool):
    info = check_avb.info(avbtool, images / "vbmeta.img")
    assert info["flags"] == 0 and {n: c[0] for n, c in info["chains"].items()} == rf.CHAINS
    assert set(info["covers"]) == {"init_boot", "vendor_boot", "system_dlkm", "vendor_dlkm"}


def test_verification_switched_off(images, avbtool, keys, tmp_path):
    bad = rf.make_images(tmp_path / "flags", keys, avbtool, flags=3)
    assert "vbmeta: verification flags are 3" in problems(bad, avbtool, keys)


def test_wrong_rollback_location(avbtool, keys, tmp_path):
    bad = rf.make_images(tmp_path / "bad", keys, avbtool, chains={**rf.CHAINS, "boot": 6})
    assert "chained partitions" in problems(bad, avbtool, keys)


def test_missing_chain(avbtool, keys, tmp_path):
    bad = rf.make_images(tmp_path / "bad", keys, avbtool, chains={k: v for k, v in rf.CHAINS.items() if k != "recovery"})
    found = problems(bad, avbtool, keys)
    assert "chained partitions" in found and "recovery: not covered" in found


def test_signed_with_another_key(images, avbtool, other_keys):
    found = problems(images, avbtool, other_keys)
    assert "vbmeta: signed with an unknown key" in found and "boot: vbmeta trusts a key that is not ours" in found


def test_public_test_key(images, avbtool, keys, monkeypatch):
    ours = check_avb.info(avbtool, images / "vbmeta.img")["key"]
    monkeypatch.setitem(check_avb.PUBLIC_KEYS, "avb_sha1", {ours: "test"})
    found = problems(images, avbtool, keys)
    assert "our own key is a public test key" in found and "boot: signed with a public test key" in found


def test_changed_contents(images, avbtool, keys):
    data = bytearray((images / "system.img").read_bytes())
    data[100] ^= 1
    (images / "system.img").write_bytes(data)
    assert "signature or hash check failed" in problems(images, avbtool, keys)


def test_replaced_image(images, avbtool, keys):
    (images / "init_boot.img").write_bytes(b"other" * 100)
    rf.run(rf.sys.executable, avbtool, "add_hash_footer", "--image", images / "init_boot.img", "--partition_name", "init_boot",
           "--partition_size", 1 << 20)
    assert "init_boot: vbmeta holds a different hash" in problems(images, avbtool, keys)


@pytest.mark.parametrize("name", ["abl", "xbl", "modem", "my_region"])
def test_firmware_refused(images, avbtool, keys, name):
    (images / f"{name}.img").write_bytes(b"firmware")
    assert f"{name}: firmware image must not be included" in problems(images, avbtool, keys)


def test_missing_image(images, avbtool, keys):
    (images / "odm.img").unlink()
    assert "odm: image is missing" in problems(images, avbtool, keys)


def test_sizes():
    limits = check_avb.BASELINE["partition_sizes"]
    assert check_avb.check_sizes(limits) == []
    assert "boot" in check_avb.check_sizes({"boot": limits["boot"] + 1})[0]
    group = check_avb.BASELINE["super_group_size"]
    assert check_avb.check_sizes({"system": group - 5, "odm": 5}) == []
    assert "total" in check_avb.check_sizes({"system": group - 5, "odm": 6})[0]


def key_sha1(keys):
    return check_avb.hashlib.sha1((keys / "avb_pkmd.bin").read_bytes()).hexdigest()


def pvmfw_images(tmp_path, keys, avbtool, **options):
    return rf.make_images(tmp_path / "pvmfw", keys, avbtool, **options)


def test_only_the_guest_key_inside_pvmfw_is_read(images, keys, other_keys, avbtool, tmp_path):
    assert check_avb.embedded_keys(images / "pvmfw.img") == {key_sha1(keys)}
    signed = pvmfw_images(tmp_path, keys, avbtool, pvmfw_signer=other_keys / "avb.pem")
    assert check_avb.embedded_keys(signed / "pvmfw.img") == {key_sha1(keys)}
    with pytest.raises(ValueError):
        (tmp_path / "plain.img").write_bytes(bytes(5000))
        check_avb.embedded_keys(tmp_path / "plain.img")


def test_pvmfw_signed_by_us_or_unsigned_needs_no_exception(images, keys, avbtool, tmp_path):
    ours = pvmfw_images(tmp_path, keys, avbtool, pvmfw_signer=keys / "avb.pem")
    for folder in (images, ours):
        assert problems(folder, avbtool, keys) == "" and check_avb.known_exceptions(folder, avbtool) == []


def test_exact_public_key_on_pvmfw_is_reported(keys, other_keys, avbtool, tmp_path, monkeypatch):
    folder = pvmfw_images(tmp_path, keys, avbtool, pvmfw_signer=other_keys / "avb.pem")
    monkeypatch.setitem(check_avb.PUBLIC_KEYS, "avb_sha1", {key_sha1(other_keys): "testkey_rsa4096"})
    assert problems(folder, avbtool, keys) == ""
    assert "public test key (testkey_rsa4096)" in check_avb.known_exceptions(folder, avbtool)[0]


@pytest.mark.parametrize("known,text", [({}, "pvmfw: signed with an unknown key"), ("testkey_rsa8192", "pvmfw: signed with a public test key")])
def test_any_other_key_on_pvmfw_fails(keys, other_keys, avbtool, tmp_path, monkeypatch, known, text):
    folder = pvmfw_images(tmp_path, keys, avbtool, pvmfw_signer=other_keys / "avb.pem")
    monkeypatch.setitem(check_avb.PUBLIC_KEYS, "avb_sha1", {key_sha1(other_keys): known} if known else {})
    assert text in problems(folder, avbtool, keys) and check_avb.known_exceptions(folder, avbtool) == []


def test_exception_is_only_for_pvmfw():
    test_key = next(k for k, v in check_avb.PUBLIC_KEYS["avb_sha1"].items() if v == "testkey_rsa4096")
    details = {"boot": {"flags": 0, "key": test_key, "covers": {}, "chains": {}, "algorithm": "SHA256_RSA4096"}}
    assert "boot: signed with a public test key" in check_avb.check_layout(details, "ours")


@pytest.mark.parametrize("public,text", [(True, "guests signed with a public test key"), (False, "guests signed with an unknown key")])
def test_wrong_guest_key_fails(keys, other_keys, avbtool, tmp_path, monkeypatch, public, text):
    folder = pvmfw_images(tmp_path, keys, avbtool, guest_key=other_keys / "avb_pkmd.bin")
    monkeypatch.setitem(check_avb.PUBLIC_KEYS, "avb_sha1", {key_sha1(other_keys): "testkey_rsa4096"} if public else {})
    found = problems(folder, avbtool, keys)
    assert text in found and "does not contain our key" in found


@pytest.mark.parametrize("name", list(rf.CHAINS))
def test_one_image_left_with_the_builds_own_key(images, keys, other_keys, avbtool, tmp_path, name):
    """The unsigned build uses a throwaway key. Forgetting to replace it on any single image must fail."""
    throwaway = rf.make_images(tmp_path / "throwaway", other_keys, avbtool)
    shutil.copy(throwaway / f"{name}.img", images)
    found = problems(images, avbtool, keys)
    assert f"{name}: signed with an unknown key" in found and "signature or hash check failed" in found
