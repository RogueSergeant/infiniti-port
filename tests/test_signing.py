import os
import shutil
import subprocess
import tempfile
import zipfile

import pytest

import release_files as rf
import check_system
import sign_args

IMAGE = "infiniti-sign-test"
APKCERTS = '''name="Settings.apk" certificate="build/make/target/product/security/platform.x509.pem" private_key="build/make/target/product/security/platform.pk8" partition="system"
name="WifiDialog.apk" certificate="packages/modules/Wifi/certs/wifi.x509.pem" private_key="packages/modules/Wifi/certs/wifi.pk8"
name="Cts.apk" certificate="build/make/target/product/security/cts_uicc_2021.x509.pem" private_key="x.pk8"
name="Vanadium.apk" certificate="PRESIGNED" private_key=""
'''
APEXKEYS = '''name="com.android.wifi.apex" public_key="w.avbpubkey" private_key="w.pem" container_certificate="w.x509.pem" container_private_key="w.pk8" partition="system" sign_tool="x"
name="com.oplus.apex" public_key="PRESIGNED" private_key="PRESIGNED" container_certificate="PRESIGNED" container_private_key="PRESIGNED" partition="vendor"
'''


def script(name, *args, passphrase=rf.PASSPHRASE, **env):
    return subprocess.run(["bash", rf.ROOT / "scripts" / name, *args], capture_output=True, text=True,
                          env={**os.environ, "KEY_PASSPHRASE": passphrase, **env})


@pytest.fixture(scope="module")
def made_keys(tmp_path_factory, avbtool):
    folder = tmp_path_factory.mktemp("made") / "keys"
    result = script("make_keys.sh", folder, avbtool)
    assert result.returncode == 0, result.stderr
    return folder


@pytest.fixture
def copy(made_keys, tmp_path):
    return shutil.copytree(made_keys, tmp_path / "copy")


def test_new_keys_are_complete_encrypted_and_private(made_keys):
    assert script("check_keys.sh", made_keys).returncode == 0
    assert {p.name.removesuffix(".pk8") for p in made_keys.glob("*.pk8")} == set(rf.KEY_NAMES)
    assert made_keys.stat().st_mode & 0o077 == 0
    assert not [p for p in made_keys.parent.iterdir() if p != made_keys]
    for path in made_keys.glob("*.pk8"):
        assert path.stat().st_mode & 0o077 == 0
    certificates = {check_system.cert_sha256(p) for p in made_keys.glob("*.x509.pem")}
    assert len(certificates) == len(rf.KEY_NAMES)


def test_keys_are_never_overwritten(made_keys, avbtool):
    before = (made_keys / "SHA256SUMS").read_text()
    assert script("make_keys.sh", made_keys, avbtool).returncode != 0
    assert (made_keys / "SHA256SUMS").read_text() == before


def test_short_passphrase_refused(tmp_path, avbtool):
    assert "16 characters" in script("make_keys.sh", tmp_path / "k", avbtool, passphrase="short").stderr
    assert not (tmp_path / "k").exists()


def test_backup_can_be_restored(copy):
    assert "Keys OK" in script("check_keys.sh", copy).stdout


def test_wrong_passphrase(copy):
    assert "wrong passphrase" in script("check_keys.sh", copy, passphrase="not the right passphrase").stderr


@pytest.mark.parametrize("name", ["platform.pk8", "avb.pem", "releasekey.x509.pem", "avb_pkmd.bin"])
def test_damaged_or_missing_backup(copy, name):
    data = bytearray((copy / name).read_bytes())
    data[len(data) // 2] ^= 1
    (copy / name).write_bytes(data)
    assert f"{name} is missing or damaged" in script("check_keys.sh", copy).stderr
    (copy / name).unlink()
    assert f"{name} is missing or damaged" in script("check_keys.sh", copy).stderr


def test_unencrypted_key_is_noticed(copy):
    env = {**os.environ, "P": rf.PASSPHRASE}
    plain = rf.run("openssl", "pkcs8", "-inform", "DER", "-in", copy / "media.pk8", "-passin", "env:P", env=env)
    (copy / "media.pk8").write_bytes(rf.run("openssl", "pkcs8", "-topk8", "-nocrypt", "-outform", "DER", input=plain))
    sums = [line for line in (copy / "SHA256SUMS").read_text().splitlines() if "media.pk8" not in line]
    (copy / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    assert "media is not encrypted" in script("check_keys.sh", copy).stderr


def test_sign_options():
    args = sign_args.arguments(APKCERTS, APEXKEYS, "/k")
    pairs = list(zip(args, args[1:]))
    for name in ("vbmeta", "boot", "dtbo", "recovery", "vbmeta_system", "vbmeta_vendor"):
        assert (f"--avb_{name}_key", "/k/avb.pem") in pairs and (f"--avb_{name}_algorithm", "SHA256_RSA4096") in pairs
    assert args[:3] == ["-o", "-d", "/k"]
    extra = [b for a, b in pairs if a == "--extra_apks"]
    assert extra == ["WifiDialog.apk=/k/releasekey", "Cts.apk=/k/releasekey", "com.android.wifi.apex=/k/releasekey"]
    assert [b for a, b in pairs if a == "--extra_apex_payload_key"] == ["com.android.wifi.apex=/k/avb.pem"]


def docker_works():
    return shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode == 0


@pytest.fixture(scope="module")
def image():
    if not docker_works():
        pytest.skip("needs docker")
    text = "FROM ubuntu:24.04\nRUN apt-get -qq update && apt-get -qq install -y --no-install-recommends openssl python3 unzip >/dev/null\n"
    subprocess.run(["docker", "build", "-q", "-t", IMAGE, "-"], input=text.encode(), check=True, capture_output=True)
    return IMAGE


@pytest.fixture
def signing(made_keys):
    """A build whose signing tools are stand-ins that report what they were given."""
    # Under the project folder, because the Mac's container system can only see the home folder.
    (rf.ROOT / "work").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=rf.ROOT / "work") as tmp:
        tmp = rf.pathlib.Path(tmp).resolve()
        (tmp / "build").mkdir()
        shutil.copytree(made_keys, tmp / "keys")
        # A copy of the project, so the keys are outside it as they must be.
        shutil.copytree(rf.ROOT / "scripts", tmp / "project/scripts", ignore=shutil.ignore_patterns("__pycache__"))
        with zipfile.ZipFile(tmp / "build/target_files.zip", "w") as z:
            z.writestr("META/apkcerts.txt", APKCERTS)
            z.writestr("META/apexkeys.txt", APEXKEYS)
        tools = {
            "sign_target_files_apks": 'openssl pkcs8 -inform DER -nocrypt -in /dev/shm/keys/platform.pk8 -out /dev/null || exit 1\n'
                                      '(exec 3<>/dev/tcp/1.1.1.1/443) 2>/dev/null && exit 1\n'
                                      '[ -z "${KEY_PASSPHRASE:-}" ] || exit 1\n'
                                      'printf "%s\\n" "$@" > "${@: -1}"',
            "ota_from_target_files": 'printf "%s\\n" "$@" > "${@: -1}"', "img_from_target_files": 'cp "$1" "$2"'}
        with zipfile.ZipFile(tmp / "build/otatools.zip", "w") as z:
            for name, body in tools.items():
                info = zipfile.ZipInfo(f"bin/{name}")
                info.create_system, info.external_attr = 3, 0o755 << 16
                z.writestr(info, "#!/bin/bash\n" + body + "\n")
        yield tmp


def sign(signing, image, **options):
    return script(signing / "project/scripts/sign.sh", signing / "build", signing / "keys", signing / "out", ENGINE="docker", IMAGE=image, **options)


def test_signing_in_a_container_without_network(signing, image):
    result = sign(signing, image)
    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in (signing / "out").iterdir()) == ["images.zip", "ota.zip", "target_files.zip"]
    args = (signing / "out/target_files.zip").read_text().splitlines()
    assert "com.android.wifi.apex=/dev/shm/keys/releasekey" in args
    assert (signing / "out/ota.zip").read_text().splitlines()[:2] == ["-k", "/dev/shm/keys/releasekey"]
    assert sorted(p.name for p in signing.iterdir()) == ["build", "keys", "out", "project"]


def test_wrong_passphrase_leaves_nothing(signing, image):
    result = sign(signing, image, passphrase="not the right passphrase")
    assert result.returncode != 0 and "Wrong passphrase" in result.stderr
    assert sorted(p.name for p in signing.iterdir()) == ["build", "keys", "project"]


def test_refuses_a_network(signing, image):
    command = ["docker", "run", "--rm", "-i", "-v", f"{rf.ROOT}/scripts:/scripts:ro", "-v", f"{signing}/keys:/keys:ro", image,
               "bash", "/scripts/sign_inside.sh"]
    result = subprocess.run(command, input=rf.PASSPHRASE + "\n", capture_output=True, text=True)
    assert result.returncode != 0 and "has network access" in result.stderr


def test_existing_output_and_missing_input_are_refused(signing):
    (signing / "out").mkdir()
    assert "already exists" in sign(signing, "none").stderr
    (signing / "out").rmdir()
    (signing / "build/otatools.zip").unlink()
    assert "otatools.zip is missing" in sign(signing, "none").stderr


@pytest.mark.parametrize("place", ["build", "project"])
def test_keys_inside_the_project_are_refused(signing, place):
    shutil.move(signing / "keys", signing / place / "keys")
    result = script(signing / "project/scripts/sign.sh", signing / "build", signing / place / "keys", signing / "out", ENGINE="docker")
    assert "Keep the keys outside" in result.stderr


@pytest.mark.parametrize("swaps,options,refused", [
    ("/dev/zram0 partition 1 0 100\n", {}, False), ("", {}, False),
    ("/dev/zram0 partition 1 0 100\n/swapfile file 1 0 -2\n", {}, True),
    ("/dev/nvme0n1p4 partition 1 0 -2\n", {"DISK_SWAP_ENCRYPTED": "1"}, False),
])
def test_keys_are_not_opened_with_swap_on_the_drive(signing, tmp_path, avbtool, swaps, options, refused):
    (tmp_path / "swaps").write_text("Filename Type Size Used Priority\n" + swaps)
    options = {**options, "SWAPS": str(tmp_path / "swaps")}
    # "false" stands in for the container program, so nothing is really signed.
    result = script(signing / "project/scripts/sign.sh", signing / "build", signing / "keys", signing / "out", ENGINE="false", **options)
    assert result.returncode != 0 and ("Swap on the drive" in result.stderr) == refused
    if refused:
        assert "Swap on the drive" in script("make_keys.sh", tmp_path / "new", avbtool, **options).stderr
        assert not (tmp_path / "new").exists()
