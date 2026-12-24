import json
import subprocess
import sys
import zipfile

import pytest

import release_files as rf
import check_system as cs


def problems(release, keys, avbtool):
    return "\n".join(cs.check(release / "target", keys, avbtool)[0])


def test_good_system_passes(release, keys, avbtool):
    found, others = cs.check(release / "target", keys, avbtool)
    assert found == []
    assert [o.split()[0] for o in others] == ["PRODUCT/app/Vanadium/Vanadium.apk"]


@pytest.mark.parametrize("path,old,new,text", [
    ("SYSTEM/build.prop", "type=user", "type=userdebug", "ro.build.type is userdebug"),
    ("SYSTEM/build.prop", "tags=release-keys", "tags=test-keys", "ro.build.tags is test-keys"),
    ("SYSTEM/build.prop", "debuggable=0", "debuggable=1", "ro.debuggable is set to"),
    ("SYSTEM/build.prop", "secure=1", "secure=0", "ro.secure is set to"),
    ("VENDOR/build.prop", "type=user", "type=eng", "ro.vendor.build.type"),
    ("SYSTEM/etc/selinux/plat_sepolicy.cil", "(type init)", "(typepermissive init)", "init is permissive"),
    ("VENDOR_BOOT/vendor_bootconfig", "qcom", "qcom\nandroidboot.selinux=permissive", "turns SELinux off"),
])
def test_changed_text(release, keys, avbtool, path, old, new, text):
    file = release / "target" / path
    before = file.read_text()
    file.write_text(before.replace(old, new))
    assert file.read_text() != before
    assert text in problems(release, keys, avbtool)


def test_debug_policy_and_no_policy(release, keys, avbtool):
    folder = release / "target/SYSTEM/etc/selinux"
    (folder / "userdebug_plat_sepolicy.cil").write_text("")
    assert "debug policy present" in problems(release, keys, avbtool)
    for path in folder.iterdir():
        path.unlink()
    assert "no SELinux policy text" in problems(release, keys, avbtool)


@pytest.mark.parametrize("name", ["SYSTEM/xbin/su", "SYSTEM/bin/magiskpolicy", "VENDOR/bin/ksud", "SYSTEM_DLKM/lib/modules/kernelsu.ko",
                                  "PRODUCT/app/KernelSU/KernelSU.apk"])
def test_root_tools(release, keys, avbtool, name):
    path = release / "target" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    assert f"root tool present: {name}" in problems(release, keys, avbtool)


def test_similar_names_are_not_root_tools():
    for name in ("SYSTEM/bin/sum", "SYSTEM/bin/surfaceflinger", "VENDOR/etc/su.txt", "SYSTEM/lib64/libsu_support.so"):
        assert not cs.ROOT_FILES.search(name)


@pytest.mark.parametrize("image,text", [
    (rf.make_image(39), "lacks CONFIG_ARM64_VA_BITS=48"), (rf.make_image(extra=b"KernelSU"), "contains KernelSU"),
    (rf.make_image(config="CONFIG_KSU=y\n"), "CONFIG_KSU=y"), (b"Image", "does not include its settings"),
])
def test_wrong_kernel(image, text):
    assert text in "\n".join(cs.check_kernel(image, 48))


def test_good_kernel():
    image = rf.make_image()
    assert cs.boot_kernel_from(rf.make_boot(image)) == image
    assert cs.check_kernel(image, 48) == []


def test_app_signed_by_others(release, keys, other_keys, avbtool):
    rf.make_app(release / "target/SYSTEM/app/App/App.apk", other_keys / "platform.x509.pem")
    assert "App.apk: not signed by us" in problems(release, keys, avbtool)


def test_unsigned_app(release, keys, avbtool):
    rf.make_app(release / "target/SYSTEM/app/App/App.apk", None)
    assert "App.apk: not signed by us" in problems(release, keys, avbtool)


@pytest.mark.parametrize("name", ["SYSTEM/app/App/App.apk", "PRODUCT/app/Vanadium/Vanadium.apk"])
def test_public_test_key_is_never_allowed(release, keys, other_keys, avbtool, monkeypatch, name):
    cert = other_keys / "platform.x509.pem"
    monkeypatch.setitem(cs.PUBLIC_KEYS, "cert_sha256", {cs.cert_sha256(cert): "platform"})
    rf.make_app(release / "target" / name, cert)
    assert f"{name}: signed with public test key platform" in problems(release, keys, avbtool)


def test_module_contents_signed_by_others(release, keys, other_keys, avbtool, tmp_path):
    image = tmp_path / "p.img"
    image.write_bytes(bytes(4096))
    rf.run(sys.executable, avbtool, "add_hashtree_footer", "--image", image, "--partition_name", "w", "--partition_size", 1 << 20,
           "--do_not_generate_fec", "--key", other_keys / "avb.pem", "--algorithm", "SHA256_RSA4096", "--hash_algorithm", "sha256")
    path = release / "target/SYSTEM/apex/com.android.wifi.apex"
    rf.make_app(path, keys / "releasekey.x509.pem", {"apex_payload.img": image.read_bytes()})
    assert "contents are not signed by us" in problems(release, keys, avbtool)


def test_compressed_module(release, keys, avbtool):
    path = release / "target/SYSTEM/apex/com.android.wifi.apex"
    inner = path.read_bytes()
    path.unlink()
    rf.make_app(path.with_suffix(".capex"), keys / "releasekey.x509.pem", {"original_apex": inner})
    assert problems(release, keys, avbtool) == ""


def test_update_certificates(release, keys, other_keys, avbtool):
    store = release / "target/SYSTEM/etc/security/otacerts.zip"
    with zipfile.ZipFile(store, "a") as z:
        z.write(other_keys / "releasekey.x509.pem", "extra.x509.pem")
    assert "trusts updates from other keys" in problems(release, keys, avbtool)
    store.unlink()
    assert "no update certificate" in problems(release, keys, avbtool)


def check_all(release, keys, avbtool):
    result = subprocess.run([sys.executable, rf.ROOT / "scripts/check_release.py", release / "target", release / "ota.zip", "--keys", keys,
                             "--avbtool", avbtool, "--kernel", release / "kernel", "--module-lists", release / "lists",
                             "--report", release / "report.json"], capture_output=True, text=True)
    return result, json.loads((release / "report.json").read_text())


def test_whole_release_passes(release, keys, avbtool):
    result, report = check_all(release, keys, avbtool)
    assert result.returncode == 0, result.stdout + result.stderr
    assert report["passed"] and report["known_exceptions"] == []


def test_whole_release_shows_the_known_exception(release, keys, avbtool, monkeypatch):
    # Real public key, but no private half here, so only the reporting is replaced.
    monkeypatch.setattr(sys, "argv", ["x", str(release / "target"), str(release / "ota.zip"), "--keys", str(keys), "--avbtool", str(avbtool),
                                      "--kernel", str(release / "kernel"), "--module-lists", str(release / "lists"),
                                      "--report", str(release / "report.json")])
    import check_release
    monkeypatch.setattr(check_release.check_avb, "known_exceptions", lambda *_: ["pvmfw: test"])
    with pytest.raises(SystemExit) as result:
        check_release.main()
    assert not result.value.code
    assert json.loads((release / "report.json").read_text())["known_exceptions"] == ["pvmfw: test"]


def test_whole_release_reports_every_kind_of_problem(release, keys, avbtool):
    (release / "kernel/modules/bus.ko").unlink()
    (release / "target/SYSTEM/xbin").mkdir()
    (release / "target/SYSTEM/xbin/su").write_text("")
    (release / "target/IMAGES/abl.img").write_bytes(b"x")
    rf.make_ota(release / "ota.zip", release / "images", keys, extra_images=["abl"])
    (release / "target/VENDOR_DLKM/lib/modules/modules.load").write_text("")
    result, report = check_all(release, keys, avbtool)
    assert result.returncode == 1 and not report["passed"]
    assert all(report["problems"].values()) and len(report["problems"]) == 5
