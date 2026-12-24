import json
import shutil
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
    ("VENDOR_BOOT/vendor_bootconfig", "qcom", "qcom enforcing=0", "turns SELinux off"),
    ("META/misc_info.txt", "avb_enable=true", 'vendor_cmdline="a=1 enforcing=0"', "turns SELinux off"),
    ("SYSTEM/build.prop", "ro.adb.secure=1", "ro.adb.secure=0", "ro.adb.secure is set to ['0'], must be 1"),
    ("SYSTEM/build.prop", "ro.adb.secure=1\n", "", "ro.adb.secure is not set"),
    ("SYSTEM/build.prop", "ro.force.debuggable=0", "ro.force.debuggable=1", "ro.force.debuggable is set to"),
    ("VENDOR/build.prop", "ro.vendor", "service.adb.root=1\nro.vendor", "service.adb.root is set to"),
    ("VENDOR/build.prop", "ro.vendor", "persist.sys.usb.config=mtp,adb\nro.vendor", "USB debugging is on from the start"),
    ("RECOVERY/RAMDISK/prop.default", "ro.debuggable=0", "ro.debuggable=1", "RECOVERY/RAMDISK/prop.default: ro.debuggable is set to"),
    ("RECOVERY/RAMDISK/prop.default", "ro.adb.secure=1", "ro.adb.secure=0", "RECOVERY/RAMDISK/prop.default: ro.adb.secure is set to"),
    ("RECOVERY/RAMDISK/prop.default", "ro.debuggable=0\n", "", "RECOVERY/RAMDISK/prop.default: ro.debuggable is not set"),
    ("ODM/etc/selinux/precompiled_sepolicy.plat_sepolicy_and_mapping.sha256", "ab", "cd", "was compiled from other policy files"),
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
    for path in (release / "target").rglob("*.cil"):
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
    (rf.make_image(config='CONFIG_CMDLINE="enforcing=0"\n'), "kernel's built-in command line turns SELinux off"),
])
def test_wrong_kernel(image, text):
    assert text in "\n".join(cs.check_kernel(image, 48))


def test_good_kernel():
    image = rf.make_image()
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


def use_policy(release, data, name="ODM/etc/selinux/precompiled_sepolicy"):
    (release / "target" / name).write_bytes(data)


@pytest.mark.parametrize("name", ["ODM/etc/selinux/precompiled_sepolicy", "RECOVERY/RAMDISK/sepolicy"])
def test_compiled_policy(release, keys, avbtool, name):
    use_policy(release, b"junk" * 1000, name)
    assert f"{name}: not a compiled SELinux policy" in problems(release, keys, avbtool)
    use_policy(release, rf.make_policy(["init", "vendor_modem"])[:30], name)
    assert f"{name}: not a compiled SELinux policy" in problems(release, keys, avbtool)
    use_policy(release, rf.make_policy(["init", "vendor_modem"], permissive=[70]), name)
    assert f"{name}: 1 permissive rule" in problems(release, keys, avbtool)
    (release / "target" / name).unlink()
    assert "compiled SELinux policy is missing" in problems(release, keys, avbtool)


def test_compiled_policy_with_a_real_start_and_junk_after(release, keys, avbtool):
    use_policy(release, rf.make_policy() + b"junk" * 1000)
    assert "does not contain 2 of the types" in problems(release, keys, avbtool)


@pytest.mark.parametrize("name", ["RECOVERY/RAMDISK/force_debuggable", "PRODUCT/etc/security/adb_keys", "SYSTEM/adb_debug.prop"])
def test_debugging_files(release, keys, avbtool, name):
    path = release / "target" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    assert f"debugging file present: {name}" in problems(release, keys, avbtool)


@pytest.mark.parametrize("line", ["setenforce 0", "    write /sys/fs/selinux/enforce 0", "echo 0 > /sys/fs/selinux/enforce",
                                  "    setprop ro.adb.secure 0", "setprop service.adb.root 1", "    seclabel u:r:su:s0"])
def test_startup_scripts_that_weaken_the_phone(release, keys, avbtool, line):
    path = release / "target/VENDOR/etc/init/x.rc"
    path.parent.mkdir(parents=True)
    path.write_text("on boot\n    setprop ro.adb.secure 1\n")
    assert problems(release, keys, avbtool) == ""
    path.write_text(f"on boot\n{line}\n")
    assert "VENDOR/etc/init/x.rc: weakens the phone" in problems(release, keys, avbtool)


def test_recovery_must_only_trust_our_updates(release, keys, other_keys, avbtool):
    store = release / "target/RECOVERY/RAMDISK/system/etc/security/otacerts.zip"
    with zipfile.ZipFile(store, "a") as z:
        z.write(other_keys / "releasekey.x509.pem", "lineage.x509.pem")
    assert "RECOVERY/RAMDISK/system/etc/security/otacerts.zip: trusts updates from other keys" in problems(release, keys, avbtool)
    store.unlink()
    assert "recovery has no update certificate" in problems(release, keys, avbtool)


def test_missing_rollback_program(release, keys, avbtool):
    (release / "target/ODM/bin/xbl_config_arb_check").unlink()
    assert "ODM/bin/xbl_config_arb_check is missing" in problems(release, keys, avbtool)


def test_app_with_only_an_old_test_signature(release, keys, other_keys, avbtool, monkeypatch):
    path = release / "target/PRODUCT/app/Vanadium/Vanadium.apk"
    cert = other_keys / "platform.x509.pem"
    rf.make_old_signature(path, cert, other_keys / "avb.pem")
    assert problems(release, keys, avbtool) == ""
    monkeypatch.setitem(cs.PUBLIC_KEYS, "cert_sha256", {cs.cert_sha256(cert): "platform"})
    assert "Vanadium.apk: signed with public test key platform" in problems(release, keys, avbtool)
    rf.make_app(path, None)
    assert "Vanadium.apk: has no signature" in problems(release, keys, avbtool)


def test_presigned_module_with_a_public_payload_key(release, keys, other_keys, avbtool, tmp_path, monkeypatch):
    image = tmp_path / "p.img"
    image.write_bytes(bytes(4096))
    rf.run(sys.executable, avbtool, "add_hashtree_footer", "--image", image, "--partition_name", "w", "--partition_size", 1 << 20,
           "--do_not_generate_fec", "--key", other_keys / "avb.pem", "--algorithm", "SHA256_RSA4096", "--hash_algorithm", "sha256")
    path = release / "target/VENDOR/apex/com.oplus.apex"
    path.parent.mkdir()
    rf.make_app(path, release / "maker/cert.pem", {"apex_payload.img": image.read_bytes()})
    with (release / "target/META/apexkeys.txt").open("a") as f:
        f.write('name="com.oplus.apex" container_certificate="PRESIGNED"\n')
    assert problems(release, keys, avbtool) == ""
    key = cs.hashlib.sha1((other_keys / "avb_pkmd.bin").read_bytes()).hexdigest()
    monkeypatch.setitem(cs.PUBLIC_KEYS, "avb_sha1", {key: "testkey_rsa4096"})
    assert "com.oplus.apex: contents are signed with public test key testkey_rsa4096" in problems(release, keys, avbtool)
    rf.make_app(path, release / "maker/cert.pem", {"other": b"x"})
    assert "com.oplus.apex: contents have no readable signature" in problems(release, keys, avbtool)


def test_test_key_with_system_rights(release, keys, other_keys, avbtool, monkeypatch):
    """This file gives extra rights to apps signed with the listed certificates."""
    cert = other_keys / "platform.x509.pem"
    der = rf.run("openssl", "x509", "-in", cert, "-outform", "DER").hex()
    (release / "target/SYSTEM/etc/selinux/plat_mac_permissions.xml").write_text(f'<policy><signer signature="{der}"/></policy>')
    monkeypatch.setitem(cs.PUBLIC_KEYS, "cert_sha256", {cs.cert_sha256(cert): "platform"})
    assert "plat_mac_permissions.xml: gives rights to public test key platform" in problems(release, keys, avbtool)


def test_userdebug_is_only_for_lineageos(release, keys, avbtool):
    for path in (release / "target").rglob("*prop*"):
        if path.is_file():
            path.write_text(path.read_text().replace("type=user", "type=userdebug"))
    policy = release / "target/SYSTEM/etc/selinux/plat_sepolicy.cil"
    policy.write_text(policy.read_text() + "(typepermissive su)\n")
    use_policy(release, rf.make_policy(["init", "vendor_modem"], permissive=[70]))
    assert "ro.build.type is userdebug" in problems(release, keys, avbtool)
    assert cs.check(release / "target", keys, avbtool, None, "userdebug")[0] == []
    policy.write_text(policy.read_text() + "(typepermissive untrusted_app)\n")
    assert "untrusted_app is permissive" in "\n".join(cs.check(release / "target", keys, avbtool, None, "userdebug")[0])


@pytest.mark.parametrize("old,new", [
    ("(allow postinstall_202604 block_device_202604 (dir (search)))", ""), (" lock open)", " lock)"), ("vendor_custom_ab_block_device", "vendor_other_device"),
    ("(allow postinstall_202604 vendor", ";(allow postinstall_202604 vendor"), ("(allow postinstall_202604 block", "(allow update_engine_202604 block"),
])
def test_rollback_check_must_be_able_to_read_the_firmware(release, keys, avbtool, old, new):
    change_text(release / "target/VENDOR/etc/selinux/vendor_sepolicy.cil", old, new)
    assert "SELinux stops the anti-rollback check from reading" in problems(release, keys, avbtool)


@pytest.mark.parametrize("old,new", [("OPTIONAL_odm=false", "OPTIONAL_odm=true"), ("POSTINSTALL_OPTIONAL_odm=false\n", ""), ("RUN_POSTINSTALL_odm=true", "RUN_POSTINSTALL_odm=false"),
                                     ("bin/xbl_config_arb_check", "bin/other"), ("TYPE_odm=erofs", "TYPE_odm=ext4")])
def test_rollback_step_in_the_build_settings(release, keys, avbtool, old, new):
    change_text(release / "target/META/postinstall_config.txt", old, new)
    assert "META/postinstall_config.txt: does not require the anti-rollback check" in problems(release, keys, avbtool)


def change_text(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def options(release, keys, avbtool, *build):
    return [str(x) for x in (release / "target", release / "signed", "--keys", keys, "--avbtool", avbtool, *build,
                             "--module-lists", release / "lists", "--report", release / "report.json")]


def check_all(release, keys, avbtool, *build, same_build=True):
    """Most tests change the unpacked files to stand for a bad build, so target_files.zip must hold the same."""
    if same_build:
        rf.zip_target(release / "signed", release / "target")
    build = build or ("--kernel", release / "kernel", "--source", release / "source")
    result = subprocess.run([sys.executable, rf.ROOT / "scripts/check_release.py", *options(release, keys, avbtool, *build)],
                            capture_output=True, text=True)
    return result, json.loads((release / "report.json").read_text())


def replace_images(release, keys, avbtool, tmp_path, **parts):
    """Rebuild everything after changing a partition, so that signatures, update and zip all agree with it."""
    images = rf.make_images(tmp_path / "changed", keys, avbtool, **parts)
    shutil.rmtree(release / "target/IMAGES")
    shutil.copytree(images, release / "target/IMAGES")
    shutil.rmtree(release / "signed")
    rf.make_signed(release / "signed", release / "target", images, keys)


def test_whole_release_passes(release, keys, avbtool):
    result, report = check_all(release, keys, avbtool)
    assert result.returncode == 0, result.stdout + result.stderr
    assert report["passed"] and report["known_exceptions"] == [] and report["build"] == "ours"


def test_whole_release_shows_the_known_exception(release, keys, avbtool, monkeypatch):
    # Real public key, but no private half here, so only the reporting is replaced.
    monkeypatch.setattr(sys, "argv", ["x", *options(release, keys, avbtool, "--kernel", release / "kernel", "--source", release / "source")])
    import check_release
    monkeypatch.setattr(check_release.check_avb, "known_exceptions", lambda *_: ["pvmfw: test"])
    with pytest.raises(SystemExit) as result:
        check_release.main()
    assert not result.value.code
    assert json.loads((release / "report.json").read_text())["known_exceptions"] == ["pvmfw: test"]


def test_whole_release_reports_every_kind_of_problem(release, keys, avbtool, tmp_path):
    replace_images(release, keys, avbtool, tmp_path, boot=rf.make_boot(rf.make_image(extra=b"old"), b"enforcing=0"))
    (release / "kernel/modules/bus.ko").unlink()
    (release / "target/SYSTEM/xbin").mkdir()
    (release / "target/SYSTEM/xbin/su").write_text("")
    (release / "target/IMAGES/abl.img").write_bytes(b"x")
    (release / "target/SYSTEM/etc/hosts").unlink()
    rf.make_ota(release / "signed/ota.zip", release / "images", keys, extra_images=["abl"])
    (release / "signed/images.zip").write_bytes(b"x")
    (release / "target/VENDOR_DLKM/lib/modules/modules.load").write_text("")
    (release / "signed/target_files.zip").write_bytes(b"x")
    result, report = check_all(release, keys, avbtool, same_build=False)
    assert result.returncode == 1 and not report["passed"]
    assert all(report["problems"].values()) and len(report["problems"]) == 11


@pytest.mark.parametrize("parts,kind,text", [
    ({"boot": rf.make_boot(rf.make_image(extra=b"stage A"))}, "kernel in system", "boot: holds a different kernel"),
    ({"recovery": rf.make_boot(rf.make_image(extra=b"stale"))}, "kernel in system", "recovery: holds a different kernel"),
    ({"boot": rf.make_boot(rf.make_image(), b"a=1 enforcing=0")}, "start options", "boot: start options turn SELinux off"),
    ({"vendor_boot": rf.make_vendor_boot(bootconfig=b"androidboot.selinux=permissive\n")}, "start options", "vendor_boot: start options turn"),
    ({"vendor_boot": rf.make_vendor_boot(b"buildvariant=userdebug")}, "start options", "say this is a userdebug build"),
])
def test_well_signed_release_with_bad_startup_images(release, keys, avbtool, tmp_path, parts, kind, text):
    """Everything is signed by us and consistent, so only reading the image itself can find the fault."""
    replace_images(release, keys, avbtool, tmp_path, **parts)
    _, report = check_all(release, keys, avbtool)
    assert [k for k, v in report["problems"].items() if v] == [kind]
    assert text in report["problems"][kind][0]


def test_lineage_release(release, keys, avbtool, tmp_path):
    """No kernel folder, and LineageOS's smaller memory layout is fine. Everything else still counts."""
    replace_images(release, keys, avbtool, tmp_path, boot=rf.make_boot(rf.make_image(39)))
    result, report = check_all(release, keys, avbtool, "--lineage", "user")
    assert result.returncode == 0, result.stdout
    assert report["build"] == "LineageOS user"
    assert not check_all(release, keys, avbtool)[1]["passed"]
    assert not check_all(release, keys, avbtool, "--lineage", "userdebug")[1]["passed"]


@pytest.mark.parametrize("name,data,kind", [
    ("SYSTEM/xbin/su", b"x", "system contents"), ("SYSTEM/app/App/App.apk", b"x", "system contents"),
    ("SYSTEM/etc/selinux/plat_sepolicy.cil", b"(typepermissive init)", "system contents"),
    ("VENDOR_DLKM/lib/modules/touch-panel.ko", rf.make_module("touch_panel", ["printk"], crcs={"printk": 0x99}), "drivers in system"),
    ("VENDOR_DLKM/lib/modules/touch-panel.ko", rf.make_module("touch_panel", release="6.12.69-stock"), "drivers in system"),
])
def test_lineage_release_gets_the_same_checks(release, keys, avbtool, name, data, kind):
    path = release / "target" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    assert check_all(release, keys, avbtool, "--lineage", "user")[1]["problems"][kind]


def test_a_driver_with_other_contents_fails_the_release(release, keys, avbtool):
    """Same name, version and symbols as ours, so only the byte comparison notices."""
    path = release / "target/VENDOR_DLKM/lib/modules/touch-panel.ko"
    path.write_bytes(path.read_bytes() + b"x")
    result, report = check_all(release, keys, avbtool)
    assert result.returncode == 1 and [k for k, v in report["problems"].items() if v] == ["kernel parts in system"]


def test_other_overlays_fail_the_release(release, keys, avbtool, tmp_path):
    replace_images(release, keys, avbtool, tmp_path, dtbo=b"other" * 1000)
    result, report = check_all(release, keys, avbtool)
    assert result.returncode == 1 and [k for k, v in report["problems"].items() if v] == ["kernel parts in system"]


def test_our_build_needs_the_source_folder(release, keys, avbtool):
    args = options(release, keys, avbtool, "--kernel", release / "kernel")
    result = subprocess.run([sys.executable, rf.ROOT / "scripts/check_release.py", *args], capture_output=True, text=True)
    assert result.returncode == 2 and "--source" in result.stderr and not (release / "report.json").exists()


def test_build_without_the_ad_list(release, keys, avbtool):
    """The report must say which kind it is, and each kind must be what it claims."""
    ours = ("--kernel", release / "kernel", "--source", release / "source")
    assert check_all(release, keys, avbtool)[1]["ad_list"] is True
    assert "Build: ours, with the ad list" in confirm(release)[1]
    assert "the ad list is still in" in "".join(check_all(release, keys, avbtool, *ours, "--no-ad-list")[1]["problems"]["ad list"])
    (release / "target/SYSTEM/etc/hosts").write_text(rf.ORIGINAL_HOSTS)
    assert "the ad list is missing" in "".join(check_all(release, keys, avbtool)[1]["problems"]["ad list"])
    result, report = check_all(release, keys, avbtool, *ours, "--no-ad-list")
    assert result.returncode == 0 and report["passed"] and report["ad_list"] is False
    assert "Build: ours, without the ad list" in confirm(release)[1]


@pytest.mark.parametrize("text", [rf.AD_LIST + "203.0.113.5 bank.example.com\n", rf.AD_LIST.replace("127.0.0.1       localhost\n", ""), "junk\n" * 9000, ""])
def test_damaged_hosts_file(release, keys, avbtool, text):
    (release / "target/SYSTEM/etc/hosts").write_text(text)
    for more in ((), ("--no-ad-list",)):
        assert check_all(release, keys, avbtool, "--kernel", release / "kernel", "--source", release / "source", *more)[1]["problems"]["ad list"]


def test_lineage_never_takes_the_ad_list_option(release, keys, avbtool):
    args = options(release, keys, avbtool, "--lineage", "user", "--no-ad-list")
    result = subprocess.run([sys.executable, rf.ROOT / "scripts/check_release.py", *args], capture_output=True, text=True)
    assert result.returncode == 2 and not (release / "report.json").exists()


def damage_zip(release, change):
    path = release / "signed/target_files.zip"
    with zipfile.ZipFile(path) as z:
        files = [(i, z.read(i)) for i in z.infolist()]
    change(files)
    with zipfile.ZipFile(path, "w") as z:
        for info, data in files:
            z.writestr(info, data)


@pytest.mark.parametrize("change,text", [
    (lambda f: f.pop(), "is not in target_files.zip"), (lambda f: f.append((zipfile.ZipInfo("SYSTEM/xbin/su"), b"x")), "SYSTEM/xbin/su is not in the unpacked files"),
    (lambda f: f.__setitem__(0, (f[0][0], b"other")), "differs"), (lambda f: f.append(f[0]), "duplicate"),
])
def test_unpacked_files_must_come_from_the_signed_zip(release, keys, avbtool, change, text):
    damage_zip(release, change)
    assert text in "".join(check_all(release, keys, avbtool, same_build=False)[1]["problems"]["unpacked files"])


def test_junk_target_files(release, keys, avbtool):
    (release / "signed/target_files.zip").write_bytes(b"junk")
    result, report = check_all(release, keys, avbtool, same_build=False)
    assert result.returncode == 1 and "cannot be read" in report["problems"]["unpacked files"][0]


def test_unpacked_with_the_real_tool(release, keys, avbtool):
    """Links are stored in the zip as text, and unzip turns them back into links."""
    (release / "target/SYSTEM/link").symlink_to("build.prop")
    rf.zip_target(release / "signed", release / "target")
    shutil.rmtree(release / "target")
    rf.run("unzip", "-q", release / "signed/target_files.zip", "-d", release / "target")
    assert (release / "target/SYSTEM/link").is_symlink()
    assert check_all(release, keys, avbtool, same_build=False)[1]["passed"]
    (release / "target/SYSTEM/link").unlink()
    (release / "target/SYSTEM/link").symlink_to("other")
    assert "differs" in "".join(check_all(release, keys, avbtool, same_build=False)[1]["problems"]["unpacked files"])


@pytest.mark.parametrize("line", ["ro.debuggable =1", "ro.debuggable\t=\t1", "  ro.debuggable=1", "ro.debuggable= 1 ", "\x0bro.debuggable=1\r", "ro.debuggable=1\nro.debuggable=0"])
def test_properties_are_read_as_android_reads_them(release, keys, avbtool, line):
    path = release / "target/VENDOR/build.prop"
    path.parent.mkdir(exist_ok=True)
    path.write_text(line)
    assert "VENDOR/build.prop: ro.debuggable is set to ['1']" in problems(release, keys, avbtool)


@pytest.mark.parametrize("text,wanted", [("# ro.debuggable=1\n  # ro.debuggable=1\n", None), ("import /vendor/other.txt\n", "loads another file"),
                                         ("ro.x=1\0\nro.debuggable=1\n", "unreadable character")])
def test_odd_property_files(release, keys, avbtool, text, wanted):
    path = release / "target/VENDOR/build.prop"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    found = problems(release, keys, avbtool)
    assert wanted in found if wanted else "VENDOR/build.prop" not in found


@pytest.mark.parametrize("text", ["(type a) (typepermissive init)", "(typepermissive shell)(typepermissive init)", "( typepermissive\n init )", "(typepermissive init) ; note"])
def test_permissive_anywhere_on_a_line(release, keys, avbtool, text):
    (release / "target/VENDOR/etc/selinux/extra.cil").write_text(text)
    assert "init is permissive" in problems(release, keys, avbtool)


def test_permissive_in_a_comment_is_fine(release, keys, avbtool):
    (release / "target/VENDOR/etc/selinux/extra.cil").write_text("; (typepermissive init)\n")
    assert "is permissive" not in problems(release, keys, avbtool)


@pytest.mark.parametrize("command", ['setprop ro.adb.secure "0"', "setprop service.adb.root '1'"])
def test_quoted_startup_commands(release, keys, avbtool, command):
    path = release / "target/VENDOR/etc/init/x.rc"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"on boot\n    {command}\n")
    assert "x.rc: weakens the phone" in problems(release, keys, avbtool)


def change_images_zip(release, change):
    with zipfile.ZipFile(release / "signed/images.zip") as z:
        files = {n: z.read(n) for n in z.namelist()}
    change(files)
    with zipfile.ZipFile(release / "signed/images.zip", "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


@pytest.mark.parametrize("change,text", [
    (lambda f: f.update({"boot.img": f["boot.img"][:-1] + b"x"}), "boot.img differs from the checked one"),
    (lambda f: f.update({"abl.img": b"x"}), "unexpected file abl.img"), (lambda f: f.update({"super.img": b"x"}), "unexpected file super.img"),
    (lambda f: f.pop("recovery.img"), "recovery.img is missing"),
    (lambda f: f.update({"super_empty.img": b"x"}), "super_empty.img is not in the checked files"),
    (lambda f: f.update({"fastboot-info.txt": b"flash abl"}), "fastboot-info.txt differs"),
])
def test_images_to_flash(release, keys, avbtool, change, text):
    change_images_zip(release, change)
    assert text in "\n".join(check_all(release, keys, avbtool)[1]["problems"]["images to flash"])


def confirm(release, *more):
    result = subprocess.run([sys.executable, rf.ROOT / "scripts/check_report.py", release / "report.json", release / "signed", *more],
                            capture_output=True, text=True)
    assert result.returncode == 0 or "Do not install" in result.stderr
    return result.returncode == 0, result.stdout + result.stderr


def test_report_matches_only_the_checked_files(release, keys, avbtool, tmp_path):
    assert not confirm(release)[0]
    check_all(release, keys, avbtool)
    ok, text = confirm(release)
    assert ok and "Build: ours" in text
    for name in ("ota.zip", "images.zip", "target_files.zip"):
        path = release / "signed" / name
        before = path.read_bytes()
        path.write_bytes(before + b"x")
        assert f"{name}: not the file that was checked" in confirm(release)[1]
        path.unlink()
        assert not confirm(release)[0]
        path.write_bytes(before)
    unpacked = tmp_path / "unpacked"
    with zipfile.ZipFile(release / "signed/images.zip") as z:
        z.extractall(unpacked)
    assert confirm(release, unpacked)[0]
    (unpacked / "abl.img").write_bytes(b"x")
    (unpacked / "boot.img").write_bytes(b"x")
    (unpacked / "recovery.img").unlink()
    text = confirm(release, unpacked)[1]
    assert all(x in text for x in ("abl.img: not in the checked", "boot.img: not the image", "recovery.img: missing"))


@pytest.mark.parametrize("change", [lambda r: r.update(passed=False), lambda r: r.update(passed="true"), lambda r: r.pop("files"),
                                    lambda r: r["files"].pop("images.zip"), lambda r: r["problems"].update(x=["bad"])])
def test_reports_that_prove_nothing(release, keys, avbtool, change):
    check_all(release, keys, avbtool)
    report = json.loads((release / "report.json").read_text())
    change(report)
    (release / "report.json").write_text(json.dumps(report))
    assert not confirm(release)[0]
