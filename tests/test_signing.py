import os
import resource
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

import pytest

import release_files as rf
import check_system
import find_keys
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


def allow_dumps():
    resource.setrlimit(resource.RLIMIT_CORE, (resource.getrlimit(resource.RLIMIT_CORE)[1],) * 2)


def script(name, *args, passphrase=rf.PASSPHRASE, **env):
    return subprocess.run(["bash", rf.ROOT / "scripts" / name, *args], capture_output=True, text=True, timeout=300, preexec_fn=allow_dumps,
                          env={**os.environ, "KEY_PASSPHRASE": passphrase, **env})


@pytest.fixture(scope="module")
def work(tmp_path_factory, avbtool):
    """A build folder with only the one file that key creation needs."""
    folder = tmp_path_factory.mktemp("work") / "build"
    (folder / "grapheneos/external/avb").mkdir(parents=True)
    shutil.copy(avbtool, folder / "grapheneos/external/avb")
    return folder


@pytest.fixture(scope="module")
def made_keys(tmp_path_factory, work):
    folder = tmp_path_factory.mktemp("made") / "keys"
    result = script("make_keys.sh", folder, work)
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


def test_keys_are_never_overwritten(made_keys, work):
    before = (made_keys / "SHA256SUMS").read_text()
    assert script("make_keys.sh", made_keys, work).returncode != 0
    assert (made_keys / "SHA256SUMS").read_text() == before


def test_short_passphrase_refused(tmp_path, work):
    assert "16 characters" in script("make_keys.sh", tmp_path / "k", work, passphrase="short").stderr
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


TOOLS = {
    "sign_target_files_apks": """#!/bin/bash
openssl pkcs8 -inform DER -nocrypt -in /dev/shm/keys/platform.pk8 -out /dev/null || exit 1
(exec 3<>/dev/tcp/1.1.1.1/443) 2>/dev/null && exit 1
[ -z "${KEY_PASSPHRASE:-}" ] || exit 1
[ "$(ulimit -c)" = 0 ] || exit 1
printf "%s\\n" "$@" > "${@: -1}"
""",
    "img_from_target_files": '#!/bin/bash\ncp "$1" "$2"\n',
    # The same steps as the real tool, using its real signing code.
    "ota_from_target_files": """#!/usr/bin/env python3
import sys, zipfile
sys.path.insert(0, "/work/otatools/releasetools")
import common, payload_signer
options = common.OPTIONS
target, out = common.ParseOptions(sys.argv[1:], "", extra_opts="k:", extra_option_handler=[payload_signer.signer_options])
options.key_passwords = common.GetKeyPasswords([options.package_key])
signer = payload_signer.PayloadSigner(options.package_key, options.private_key_suffix, options.key_passwords[options.package_key],
                                      options.payload_signer)
signed = signer.SignPayload(target)
with zipfile.ZipFile(out, "w") as z:
    z.write(signed, "payload.bin")
    z.writestr("size", str(signer.maximum_signature_size))
common.Cleanup()
""",
    # Not the real program. It also searches the drive at every call, while the real code's temporary files still exist.
    "delta_generator": """#!/usr/bin/env python3
import hashlib, pathlib, subprocess, sys
args = dict(a[2:].split("=", 1) for a in sys.argv[1:])
search = subprocess.run(["python3", "/scripts/find_keys.py", "/dev/shm/keys", "/tmp/note", "/work", "/out"], capture_output=True, text=True)
with open("/out/during.log", "a") as f:
    f.write(f"searched\\n{search.stderr}")
if "out_maximum_signature_size_file" in args:
    pathlib.Path(args["out_maximum_signature_size_file"]).write_text("512")
    sys.exit()
data = pathlib.Path(args["in_file"]).read_bytes()
for name in ("out_hash_file", "out_metadata_hash_file"):
    if name in args:
        pathlib.Path(args[name]).write_bytes(hashlib.sha256(data + name.encode()).digest())
if "out_file" in args:
    pathlib.Path(args["out_file"]).write_bytes(pathlib.Path(args["payload_signature_file"]).read_bytes())
""",
}


@pytest.fixture
def signing(made_keys):
    """A build whose heavy signing tools are stand-ins, around Android's real update-signing code."""
    tools = rf.get_release_tools()
    # Under the project folder, because the Mac's container system can only see the home folder.
    with tempfile.TemporaryDirectory(dir=rf.ROOT / "work") as tmp:
        tmp = rf.pathlib.Path(tmp).resolve()
        (tmp / "work/build").mkdir(parents=True)
        shutil.copytree(made_keys, tmp / "keys")
        # A copy of the project, so the keys are outside it as they must be.
        shutil.copytree(rf.ROOT / "scripts", tmp / "project/scripts", ignore=shutil.ignore_patterns("__pycache__"))
        with zipfile.ZipFile(tmp / "work/build/target_files.zip", "w") as z:
            z.writestr("META/apkcerts.txt", APKCERTS)
            z.writestr("META/apexkeys.txt", APEXKEYS)
        make_tools(tmp, TOOLS, tools)
        yield tmp


def make_tools(tmp, programs, tools=None):
    tools = tools or rf.get_release_tools()
    with zipfile.ZipFile(tmp / "work/build/otatools.zip", "w") as z:
        for name, text in programs.items():
            info = zipfile.ZipInfo(f"bin/{name}")
            info.create_system, info.external_attr = 3, 0o755 << 16
            z.writestr(info, text)
        for path in tools.glob("*.py"):
            z.write(path, f"releasetools/{path.name}")


def sign(signing, image, **options):
    return script(signing / "project/scripts/sign.sh", signing / "work/build", signing / "keys", signing / "work/out", **{"ENGINE": "docker", "IMAGE": image, **options})


def unlocked(folder):
    """What to look for, opened in this test's memory only."""
    keys = {}
    for path in [*folder.glob("*.pk8"), folder / "avb.pem"]:
        form = "DER" if path.suffix == ".pk8" else "PEM"
        der = rf.run("openssl", "pkey", "-inform", form, "-in", path, "-passin", f"pass:{rf.PASSPHRASE}", "-outform", "DER")
        keys.update({p: path.name for p in find_keys.primes(der)})
    assert len(keys) == 20
    return keys


def left(signing):
    return sorted(p.name for p in (signing / "work").iterdir())


def change(path, old, new):
    text = path.read_text()
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))


def test_signing_in_a_container_without_network(signing, image):
    result = sign(signing, image)
    assert result.returncode == 0, result.stderr
    out = signing / "work/out"
    assert sorted(p.name for p in out.iterdir()) == ["during.log", "images.zip", "ota.zip", "target_files.zip"]
    assert "com.android.wifi.apex=/dev/shm/keys/releasekey" in (out / "target_files.zip").read_text().splitlines()
    assert left(signing) == ["build", "out"]
    # Searched at each of the two calls, and nothing was found, then or now.
    assert (out / "during.log").read_text() == "searched\n" * 2
    assert find_keys.scan([signing], unlocked(signing / "keys")) == []


def test_real_update_signing_code_makes_a_valid_signature(signing, image, tmp_path):
    assert sign(signing, image).returncode == 0
    with zipfile.ZipFile(signing / "work/out/ota.zip") as z:
        assert z.read("size") == b"512"
        (tmp_path / "signature").write_bytes(z.read("payload.bin"))
    data = (signing / "work/out/target_files.zip").read_bytes() + b"out_hash_file"
    (tmp_path / "digest").write_bytes(rf.hashlib.sha256(data).digest())
    rf.run("openssl", "pkeyutl", "-verify", "-certin", "-inkey", signing / "keys/releasekey.x509.pem", "-in", tmp_path / "digest",
           "-sigfile", tmp_path / "signature", "-pkeyopt", "digest:sha256")


def use_the_old_command(signing):
    change(signing / "project/scripts/sign_inside.sh", """--payload_signer openssl \\
  --payload_signer_args "pkeyutl -sign -inkey $open/releasekey.pem -pkeyopt digest:sha256" \\
  --payload_signer_maximum_signature_size 512""", "")


def test_the_old_command_did_leak_and_the_search_sees_it(signing, image):
    """Without either protection, the real code writes the release key to the drive for a moment."""
    use_the_old_command(signing)
    change(signing / "project/scripts/sign_inside.sh", "install -m 755 /scripts/openssl_guard.sh bin/openssl", "")
    assert sign(signing, image).returncode == 0
    found = (signing / "work/out/during.log").read_text()
    assert "/work/key-" in found and "contains the unlocked key releasekey" in found


@pytest.mark.parametrize("own", [False, True])
def test_the_guard_stops_the_old_command(signing, image, own):
    """Also when the build brings its own openssl, which its tools would use first."""
    use_the_old_command(signing)
    if own:
        make_tools(signing, {**TOOLS, "openssl": '#!/bin/sh\nexec /usr/bin/openssl "$@"\n'})
    result = sign(signing, image)
    assert result.returncode != 0 and "Refused: openssl pkcs8 would write a private key to /work/key-" in result.stderr + result.stdout
    assert left(signing) == ["build"]


@pytest.mark.parametrize("leak", [
    "cp /dev/shm/keys/platform.pk8 /work/x", "cat /dev/shm/keys/avb.pem > /out/x", "mkdir /work/d; (echo log; cat /dev/shm/keys/releasekey.pem) > /work/d/log",
    "python3 -m zipfile -c /out/x.zip /dev/shm/keys/media.pk8", "cp /dev/shm/keys/nfc.pk8 /work/x; exit 1",
])
def test_a_leaked_key_stops_signing(signing, image, leak):
    make_tools(signing, {**TOOLS, "img_from_target_files": f"#!/bin/bash\n{leak}\ncp \"$1\" \"$2\"\n"})
    result = sign(signing, image)
    assert result.returncode != 0 and "Do not use these keys again" in result.stderr and "contains the unlocked key" in result.stderr
    assert left(signing) == ["build", "leaked-keys.txt"]


def test_search_finds_every_form_of_a_key(keys, tmp_path):
    folder = tmp_path / "unlocked"
    folder.mkdir()
    shutil.copy(keys / "avb.pem", folder)
    wanted = find_keys.load(folder)
    forms = tmp_path / "forms"
    forms.mkdir()
    for name, args in {"pkcs8.der": ["pkcs8", "-topk8", "-nocrypt", "-outform", "DER"], "pkcs8.pem": ["pkcs8", "-topk8", "-nocrypt"],
                       "pkcs1.der": ["rsa", "-traditional", "-outform", "DER"], "pkcs1.pem": ["rsa", "-traditional"]}.items():
        rf.run("openssl", *args, "-in", keys / "avb.pem", "-out", forms / name)
    (forms / "deep").write_bytes(bytes(find_keys.CHUNK - 700) + (forms / "pkcs8.der").read_bytes())
    assert len(find_keys.scan([forms], wanted)) == 5
    safe = tmp_path / "safe"
    safe.mkdir()
    rf.run("openssl", "pkcs8", "-topk8", "-in", keys / "avb.pem", "-passout", "pass:x", "-out", safe / "encrypted.pem")
    rf.run("openssl", "genrsa", "-out", safe / "another.pem", "2048")
    shutil.copy(keys / "releasekey.x509.pem", safe)
    assert find_keys.scan([safe], wanted) == []
    with pytest.raises(ValueError):
        find_keys.load(safe / "none")


def test_wrong_passphrase_leaves_nothing(signing, image):
    result = sign(signing, image, passphrase="not the right passphrase")
    assert result.returncode != 0 and "Wrong passphrase" in result.stderr
    assert left(signing) == ["build"]


def test_refuses_a_network(signing, image):
    command = ["docker", "run", "--rm", "-i", "-v", f"{rf.ROOT}/scripts:/scripts:ro", "-v", f"{signing}/keys:/keys:ro", image,
               "bash", "/scripts/sign_inside.sh"]
    result = subprocess.run(command, input=rf.PASSPHRASE + "\n", capture_output=True, text=True)
    assert result.returncode != 0 and "has network access" in result.stderr


def test_container_keeps_no_log_or_crash_dump(signing):
    (signing / "engine").write_text(f'#!/bin/sh\necho "$@" > {signing}/command\nexit 1\n')
    (signing / "engine").chmod(0o755)
    script(signing / "project/scripts/sign.sh", signing / "work/build", signing / "keys", signing / "work/out", ENGINE=str(signing / "engine"))
    command = (signing / "command").read_text()
    for option in ("--network none", "--read-only", "--log-driver none", "--ulimit core=0:0", "--rm"):
        assert option in command
    assert rf.PASSPHRASE not in command


def test_existing_output_and_missing_input_are_refused(signing):
    (signing / "work/out").mkdir()
    assert "already exists" in sign(signing, "none").stderr
    (signing / "work/out").rmdir()
    (signing / "work/build/otatools.zip").unlink()
    assert "otatools.zip is missing" in sign(signing, "none").stderr


@pytest.mark.parametrize("place", ["work/build", "work", "work/home", "project"])
def test_keys_near_the_build_or_project_are_refused(signing, work, place):
    folder = signing / place / "keys"
    folder.parent.mkdir(exist_ok=True)
    shutil.move(signing / "keys", folder)
    (signing / "link").symlink_to(folder)
    (signing / "parent").symlink_to(folder.parent)
    for path in (folder, signing / "link", signing / "parent/keys"):
        result = script(signing / "project/scripts/sign.sh", signing / "work/build", path, signing / "work/out", ENGINE="false")
        assert result.returncode != 0 and "Keep the keys outside" in result.stderr
    # Making new ones there is refused as well, including one level further down a folder that does not exist yet.
    shutil.copytree(work / "grapheneos", signing / "work/grapheneos")
    for path in (folder.parent / "new", folder.parent / "a/b/new", signing / "parent/new"):
        result = script(signing / "project/scripts/make_keys.sh", path, signing / "work")
        assert result.returncode != 0 and "Keep the keys outside" in result.stderr and not path.exists()


def test_a_build_inside_the_keys_folder_is_refused(signing):
    (signing / "keys/deep").mkdir()
    shutil.move(signing / "work", signing / "keys/deep/work")
    result = script(signing / "project/scripts/sign.sh", signing / "keys/deep/work/build", signing / "keys", signing / "keys/deep/work/out", ENGINE="false")
    assert "Keep the keys outside" in result.stderr


@pytest.mark.parametrize("breakage", [
    lambda s: (s / "find_keys.py").unlink(), lambda s: (s / "openssl_guard.sh").unlink(),
    lambda s: change(s / "sign_inside.sh", "--payload_signer openssl", "--other"), lambda s: (s / "sign_inside.sh").unlink(),
])
def test_no_keys_are_made_without_the_leak_protection(signing, work, breakage):
    breakage(signing / "project/scripts")
    result = script(signing / "project/scripts/make_keys.sh", signing / "new", work)
    assert result.returncode != 0 and "Do not make keys" in result.stderr and not (signing / "new").exists()


@pytest.mark.parametrize("swaps,options,refused", [
    ("/dev/zram0 partition 1 0 100\n", {}, False), ("", {}, False),
    ("/dev/zram0 partition 1 0 100\n/swapfile file 1 0 -2\n", {}, True),
    ("/dev/nvme0n1p4 partition 1 0 -2\n", {"DISK_SWAP_ENCRYPTED": "1"}, False),
])
def test_keys_are_not_opened_with_swap_on_the_drive(signing, tmp_path, work, swaps, options, refused):
    (tmp_path / "swaps").write_text("Filename Type Size Used Priority\n" + swaps)
    options = {**options, "SWAPS": str(tmp_path / "swaps")}
    # "false" stands in for the container program, so nothing is really signed.
    result = script(signing / "project/scripts/sign.sh", signing / "work/build", signing / "keys", signing / "work/out", ENGINE="false", **options)
    assert result.returncode != 0 and ("Swap on the drive" in result.stderr) == refused
    if refused:
        assert "Swap on the drive" in script("make_keys.sh", tmp_path / "new", work, **options).stderr
        assert not (tmp_path / "new").exists()


def fake(folder, name, text):
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(text)
    (folder / name).chmod(0o755)
    return {"PATH": f"{folder}:{os.environ['PATH']}"}


@pytest.mark.parametrize("command,why", [("chmod 000 /work/x", "x"), ("mkdir /work/d && touch /work/d/a && chmod 000 /work/d", "d"),
                                         ("", "bad.zip")])
def test_a_search_that_cannot_finish_is_not_called_a_leak(signing, image, command, why):
    if why == "bad.zip":
        command = """python3 - <<'X'
import zipfile
with zipfile.ZipFile('/work/bad.zip', 'w') as z: z.writestr('a', 'content')
data = open('/work/bad.zip', 'rb').read().replace(b'content', b'CONTENT', 1)
open('/work/bad.zip', 'wb').write(data)
X"""
    make_tools(signing, {**TOOLS, "img_from_target_files": f'#!/bin/bash\ntouch /work/x\n{command}\ncp "$1" "$2"\n'})
    result = sign(signing, image)
    assert result.returncode != 0 and not (signing / "work/out").exists()
    assert "could not finish" in result.stderr and "keys may be fine" in result.stderr and "Do not use these keys again" not in result.stderr
    # What it left behind is kept, so that the next run can search it.
    kept = [p for p in (signing / "work").iterdir() if ".unfinished." in p.name]
    assert len(kept) == 1
    subprocess.run(["chmod", "-R", "u+rwX", kept[0]])


def test_a_found_key_counts_even_if_the_search_cannot_finish(signing, image):
    make_tools(signing, {**TOOLS, "img_from_target_files": "#!/bin/bash\ntouch /work/a; chmod 000 /work/a\ncp /dev/shm/keys/nfc.pk8 /work/b\n"})
    result = sign(signing, image)
    assert "Do not use these keys again" in result.stderr and "keys may be fine" not in result.stderr


def test_find_keys_exit_codes(keys, tmp_path):
    folder, place = tmp_path / "unlocked", tmp_path / "place"
    folder.mkdir()
    place.mkdir()
    shutil.copy(keys / "avb.pem", folder)

    def code():
        return subprocess.run(["python3", rf.ROOT / "scripts/find_keys.py", folder, tmp_path / "note", place], capture_output=True).returncode
    assert code() == 0
    shutil.copy(keys / "avb.pem", place)
    assert code() == 10
    (folder / "avb.pem").write_text("junk")
    assert code() not in (0, 10)
    assert subprocess.run(["python3", rf.ROOT / "scripts/find_keys.py", folder, tmp_path / "note", place / "none"], capture_output=True).returncode not in (0, 10)


def kill_signing(signing, image, leak):
    """Stop the container the hard way, as running out of memory would."""
    make_tools(signing, {**TOOLS, "sign_target_files_apks": f"#!/bin/bash\n{leak}\ntouch /work/ready\nsleep 60\n"})
    env = fake(signing / "bin", "engine", f'#!/bin/bash\nshift\nexec docker run --cidfile {signing}/cid "$@"\n')
    process = subprocess.Popen(["bash", signing / "project/scripts/sign.sh", signing / "work/build", signing / "keys", signing / "work/out"],
                               env={**os.environ, **env, "ENGINE": "engine", "IMAGE": image, "KEY_PASSPHRASE": rf.PASSPHRASE}, stderr=subprocess.PIPE, text=True)
    for _ in range(300):
        if list((signing / "work").glob("out.unfinished.*/work/ready")):
            break
        time.sleep(0.1)
    rf.run("docker", "kill", (signing / "cid").read_text().strip())
    errors = process.communicate(timeout=60)[1]
    assert process.returncode != 0 and "interrupted" in errors
    make_tools(signing, TOOLS)


def test_killed_signing_is_searched_by_the_next_run(signing, image):
    kill_signing(signing, image, "true")
    result = sign(signing, image)
    assert result.returncode == 0 and "last signing was interrupted" in result.stderr
    assert left(signing) == ["build", "out"]


def test_key_left_by_a_killed_signing_is_found(signing, image):
    kill_signing(signing, image, "cp /dev/shm/keys/platform.pk8 /work/key-1")
    result = sign(signing, image)
    assert result.returncode != 0 and "last signing was interrupted" in result.stderr
    assert "contains the unlocked key platform.pk8" in result.stderr and "Do not use these keys again" in result.stderr
    assert left(signing) == ["build", "leaked-keys.txt"]


def test_leftovers_survive_a_wrong_passphrase(signing, image):
    kill_signing(signing, image, "true")
    assert "Wrong passphrase" in sign(signing, image, passphrase="not the right passphrase").stderr
    assert any(".unfinished." in name for name in left(signing))


@pytest.mark.parametrize("command", ["check_keys.sh", "make_keys.sh"])
def test_swap_is_checked_and_dumps_are_off_before_keys_are_unlocked(copy, tmp_path, work, command):
    args = [copy] if command == "check_keys.sh" else [tmp_path / "new", work]
    real = shutil.which("openssl")
    env = fake(tmp_path / "bin", "openssl", f'#!/bin/bash\necho "dumps $(ulimit -c) $(ulimit -H -c)" >> {tmp_path}/calls\nexec {real} "$@"\n')
    (tmp_path / "swaps").write_text("Filename Type\n/swapfile file\n")
    result = script(command, *args, SWAPS=str(tmp_path / "swaps"), **env)
    assert result.returncode != 0 and "Swap on the drive" in result.stderr and not (tmp_path / "calls").exists()
    assert script(command, *args, **env).returncode == 0
    assert set((tmp_path / "calls").read_text().splitlines()) == {"dumps 0 0"}


@pytest.mark.parametrize("step,number,name", [("genrsa", 1, "bluetooth"), ("pkcs8 ", 3, "media"), ("req ", 2, "gmscompat_lib"), ("genrsa", 10, "avb"), ("pkey ", 1, "avb")])
def test_a_failed_step_stops_key_creation_clearly(tmp_path, work, step, number, name):
    real = shutil.which("openssl")
    env = fake(tmp_path / "bin", "openssl", f"""#!/bin/bash
if [[ "$* " == {step.strip()}\\ * ]]; then
  echo x >> {tmp_path}/count
  [[ $(wc -l < {tmp_path}/count) -ne {number} ]] || {{ echo "made-up openssl error" >&2; exit 1; }}
fi
exec {real} "$@"
""")
    result = script("make_keys.sh", tmp_path / "new", work, **env)
    assert result.returncode != 0
    assert f"Making the {name} key failed" in result.stderr and "No keys were kept" in result.stderr and "made-up openssl error" in result.stderr
    assert not [p for p in tmp_path.iterdir() if p.name.startswith("new")]


def test_keys_are_proven_before_they_are_kept(tmp_path, work):
    """A step can report success and still write rubbish."""
    real = shutil.which("openssl")
    env = fake(tmp_path / "bin", "openssl", f"""#!/bin/bash
[[ "$1 $*" != req*nfc* ]] || {{ {real} req -new -x509 -newkey rsa:2048 -nodes -keyout /dev/null -subj /CN=x -out "${{@: -1}}" 2>/dev/null; exit; }}
exec {real} "$@"
""")
    result = script("make_keys.sh", tmp_path / "new", work, **env)
    assert result.returncode != 0 and "nfc does not match its certificate" in result.stderr and "No keys were kept" in result.stderr
    assert not (tmp_path / "new").exists()


def test_keys_work_without_a_keyboard(tmp_path, work):
    """OpenSSL 4.1.1 looks at the keyboard input even when it has the passphrase, and fails if that is a socket."""
    ours, theirs = socket.socketpair()
    with ours, theirs:
        for command, *args in (["make_keys.sh", tmp_path / "new", work], ["check_keys.sh", tmp_path / "new"]):
            result = subprocess.run(["bash", rf.ROOT / "scripts" / command, *args], stdin=theirs, capture_output=True, text=True, timeout=300,
                                    env={**os.environ, "KEY_PASSPHRASE": rf.PASSPHRASE}, start_new_session=True)
            assert result.returncode == 0, result.stderr


def test_a_typed_passphrase_still_works(tmp_path, work):
    typed = f"{rf.PASSPHRASE}\n" * 2
    env = {k: v for k, v in os.environ.items() if k != "KEY_PASSPHRASE"}
    for command, *args in (["make_keys.sh", tmp_path / "new", work], ["check_keys.sh", tmp_path / "new"]):
        result = subprocess.run(["bash", rf.ROOT / "scripts" / command, *args], input=typed, capture_output=True, text=True, timeout=300, env=env)
        assert result.returncode == 0, result.stderr


def leftovers(signing):
    folder = signing / "work/out.unfinished.abc/work"
    folder.mkdir(parents=True)
    return folder


def unlock(signing, name, target):
    rf.run("openssl", "pkcs8", "-inform", "DER", "-in", signing / f"keys/{name}.pk8", "-passin", f"pass:{rf.PASSPHRASE}", "-topk8", "-nocrypt",
           "-outform", "DER", "-out", target)


def test_leftovers_are_kept_until_they_were_really_searched(signing, image):
    folder = leftovers(signing)
    with zipfile.ZipFile(folder / "bad.zip", "w") as z:
        z.writestr("a", "content")
    (folder / "bad.zip").write_bytes((folder / "bad.zip").read_bytes().replace(b"content", b"CONTENT", 1))
    for _ in range(2):
        result = sign(signing, image)
        assert result.returncode != 0 and "could not finish" in result.stderr and "Do not use these keys again" not in result.stderr
        assert left(signing) == ["build", "out.unfinished.abc"] and (folder / "bad.zip").exists()
    (folder / "bad.zip").unlink()
    assert sign(signing, image).returncode == 0 and left(signing) == ["build", "out"]


def test_a_found_key_counts_even_if_it_cannot_be_noted(tmp_path, made_keys):
    """For example because the drive is full."""
    unlocked, place = tmp_path / "unlocked", tmp_path / "place"
    unlocked.mkdir()
    place.mkdir()
    rf.run("openssl", "pkcs8", "-inform", "DER", "-in", made_keys / "nfc.pk8", "-passin", f"pass:{rf.PASSPHRASE}", "-topk8", "-nocrypt",
           "-outform", "DER", "-out", unlocked / "nfc.pk8")
    shutil.copy(unlocked / "nfc.pk8", place / "x")
    result = subprocess.run([sys.executable, rf.ROOT / "scripts/find_keys.py", unlocked, tmp_path / "none/note", place], capture_output=True, text=True)
    assert result.returncode == 10 and "contains the unlocked key nfc" in result.stderr and "could not note" in result.stderr


def test_leftovers_are_kept_if_the_leak_could_not_be_noted(signing, image):
    folder = leftovers(signing)
    unlock(signing, "nfc", folder / "a")
    source = signing / "project/scripts/find_keys.py"
    source.write_text(source.read_text().replace('open(note, "a")', 'open("/none/note", "a")'))
    result = sign(signing, image)
    assert result.returncode != 0 and "Do not use these keys again" in result.stderr and "may be fine" not in result.stderr
    assert (folder / "a").exists()


def test_leak_found_in_a_search_that_was_stopped(signing, image, work, tmp_path):
    folder = leftovers(signing)
    unlock(signing, "platform", folder / "a")
    with (folder / "b").open("wb") as f:
        f.truncate(60 << 30)  # takes no space, but takes a while to search
    env = fake(signing / "bin", "engine", f'#!/bin/bash\nshift\nexec docker run --cidfile {signing}/cid "$@"\n')
    process = subprocess.Popen(["bash", signing / "project/scripts/sign.sh", signing / "work/build", signing / "keys", signing / "work/out"],
                               env={**os.environ, **env, "ENGINE": "engine", "IMAGE": image, "KEY_PASSPHRASE": rf.PASSPHRASE}, stderr=subprocess.PIPE, text=True)
    for _ in range(80):
        if list((signing / "work").glob("out.unfinished.*/work/leaked")):
            break
        time.sleep(0.1)
    rf.run("docker", "kill", (signing / "cid").read_text().strip())
    errors = process.communicate(timeout=60)[1]
    assert process.returncode != 0 and "Do not use these keys again" in errors and "platform" in errors
    assert (folder / "a").exists()
    # The next run must refuse, whatever happens to the leftovers.
    shutil.rmtree(folder.parent)
    assert "Do not use these keys again" in sign(signing, "none").stderr
    # New keys are fine.
    shutil.rmtree(signing / "keys")
    assert script("make_keys.sh", tmp_path / "new", work).returncode == 0
    shutil.copytree(tmp_path / "new", signing / "keys")
    for path in (signing / "work").glob("out.unfinished.*"):
        shutil.rmtree(path)
    assert sign(signing, image).returncode == 0


def test_a_leak_is_remembered_without_storing_a_secret(signing, image):
    make_tools(signing, {**TOOLS, "img_from_target_files": "#!/bin/bash\ncp /dev/shm/keys/avb.pem /dev/shm/keys/releasekey.pk8 /work/\n"})
    assert "Do not use these keys again" in sign(signing, image).stderr
    text = (signing / "work/leaked-keys.txt").read_text()
    public = [rf.run("openssl", "x509", "-in", signing / "keys/releasekey.x509.pem", "-pubkey", "-noout"), (signing / "keys/avb_public.pem").read_bytes()]
    assert set(text.split()) == {rf.hashlib.sha256(p).hexdigest() for p in public}
    make_tools(signing, TOOLS)
    result = sign(signing, "none", ENGINE="false")
    assert result.returncode != 0 and "Do not use these keys again" in result.stderr and "avb" in result.stderr and "releasekey" in result.stderr


def test_leak_noted_by_a_run_that_was_killed_completely(signing):
    """If sign.sh itself was killed too, only the note in its folder is left."""
    (leftovers(signing) / "leaked").write_text("nfc\n")
    result = sign(signing, "none")
    assert result.returncode != 0 and "Do not use these keys again" in result.stderr and "nfc" in result.stderr
    assert (signing / "work/leaked-keys.txt").exists()


def test_new_keys_are_not_blamed_for_an_old_leak(signing, image):
    """The note names keys as they were in that run. Someone may have made new ones since."""
    (leftovers(signing) / "leaked").write_text("nfc\n")
    (signing / "work/out.unfinished.abc/ids").write_text(f"{'a' * 64} nfc\n{'b' * 64} media\n")
    assert sign(signing, image).returncode == 0
    assert (signing / "work/leaked-keys.txt").read_text() == "a" * 64 + "\n"


def test_unreadable_public_keys_stop_signing_after_a_leak(signing):
    (signing / "work/leaked-keys.txt").write_text("0" * 64 + "\n")
    (signing / "keys/nfc.x509.pem").write_text("junk")
    assert "cannot read the public part of nfc" in sign(signing, "none").stderr
