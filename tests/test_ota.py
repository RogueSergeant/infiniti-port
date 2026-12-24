import pytest

import release_files as rf
import check_ota


@pytest.fixture
def make(good, keys, tmp_path):
    def build(**options):
        return rf.make_ota(tmp_path / "ota.zip", good / "images", keys, **options)
    return build


@pytest.fixture
def problems(good, keys):
    return lambda package: "\n".join(check_ota.check(package, good / "images", keys / "releasekey.x509.pem"))


def test_message_decoder():
    data = rf.field(1, 300) + rf.field(2, b"abc") + rf.field(2, b"d")
    assert check_ota.fields(data) == {1: [300], 2: [b"abc", b"d"]}
    with pytest.raises(ValueError):
        check_ota.fields(data[:-3] + b"\x12\x09a")


def test_good_update_passes(make, problems):
    assert problems(make()) == ""


def test_wrong_zip_signature(make, problems, other_keys):
    assert problems(make(zip_keys=other_keys)) == "package signature is not from our release key"


def test_unsigned_zip(make, problems):
    package = make()
    data = package.read_bytes()
    size = int.from_bytes(data[-2:], "little")
    package.write_bytes(data[:-size - 2] + b"\0\0")
    assert "no whole-file signature" in problems(package)


def test_wrong_payload_signature(make, problems, other_keys):
    found = problems(make(payload_key=other_keys / "avb.pem"))
    assert "payload metadata is not signed by our" in found and "payload is not signed by our" in found


def test_changed_payload(make, problems):
    found = problems(make(damage="payload"))
    assert "payload hash does not match" in found and "payload is not signed" in found


def test_changed_zip(make, problems):
    assert "package signature" in problems(make(damage="zip"))


def test_other_certificate_named(make, problems):
    assert "names a different certificate" in problems(make(cert="platform"))


@pytest.mark.parametrize("change,text", [
    ({"pre-device": "corvette"}, "built for corvette"), ({"pre-device": ""}, "an unnamed device"),
    ({"pre-device": "OP611FL1|corvette"}, "built for"), ({"ota-type": "BLOCK"}, "not an A/B update"),
    ({"post-build": "a/b/c:17/X/1:userdebug/release-keys"}, "not a user/release-keys"),
    ({"post-build": "a/b/c:17/X/1:user/test-keys"}, "not a user/release-keys"),
    ({"ota-wipe": "yes"}, "ota-wipe"), ({"ota-downgrade": "yes"}, "ota-downgrade"), ({"pre-build": "x"}, "pre-build"),
])
def test_wrong_description(make, problems, change, text):
    assert text in problems(make(metadata=change))


def test_firmware_in_update(make, problems):
    assert "unexpected partitions in update: abl, xbl" in problems(make(extra_images=["abl", "xbl"]))


def test_partition_missing(make, problems):
    assert "partitions missing from update: odm" in problems(make(skip=["odm"]))


@pytest.mark.parametrize("steps", [(), (("odm", "bin/xbl_config_arb_check", 1),), (("odm", "bin/other", 0),), (("vendor", "bin/xbl_config_arb_check", 0),)])
def test_rollback_check_is_required(make, problems, steps):
    assert "odm: does not run the anti-rollback check" in problems(make(postinstall=steps))


def test_rollback_check_names_the_right_filesystem(make, problems):
    assert "odm: does not run the anti-rollback check" in problems(make(filesystem=b"ext4"))


def test_userdebug_only_when_asked(make, good, keys):
    package, cert = make(metadata={"post-build": "a/b/c:17/X/1:userdebug/release-keys"}), keys / "releasekey.x509.pem"
    assert "not a user/release-keys" in "\n".join(check_ota.check(package, good / "images", cert))
    assert check_ota.check(package, good / "images", cert, "userdebug") == []
    # LineageOS gives its userdebug builds OnePlus's "user" name.
    assert check_ota.check(make(), good / "images", cert, "userdebug") == []


def test_incremental(make, problems):
    assert "odm: is an incremental update" in problems(make(incremental=["odm"]))


def test_images_differ(make, keys, good, tmp_path):
    package = make()
    rf.shutil.copytree(good / "images", tmp_path / "images")
    with (tmp_path / "images/odm.img").open("r+b") as f:
        f.write(b"changed")
    assert check_ota.check(package, tmp_path / "images", keys / "releasekey.x509.pem") == ["odm: update differs from the checked image"]


def test_not_an_update(problems, tmp_path):
    (tmp_path / "x.zip").write_bytes(b"nothing useful here")
    assert "unreadable package" in problems(tmp_path / "x.zip")


def test_saved_oxygenos_images(make, good, tmp_path):
    with rf.zipfile.ZipFile(make(extra_images=[])) as z:
        z.extract("payload.bin", tmp_path)
    images = rf.shutil.copytree(good / "images", tmp_path / "images")
    command = [rf.sys.executable, rf.ROOT / "scripts/check_ota.py", "--stock", tmp_path / "payload.bin", images]
    assert b"All 16 OxygenOS images match" in rf.run(*command)
    (images / "boot.img").write_bytes(b"other")
    (images / "odm.img").unlink()
    result = rf.subprocess.run(command, capture_output=True, text=True)
    assert result.returncode and "boot: update differs" in result.stderr and "odm: no matching image" in result.stderr
