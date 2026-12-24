import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("device_apply", ROOT / "device/apply.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
LISTS = {"system_dlkm": ["zram.ko"], "vendor_boot": ["ufs.ko"], "recovery": ["ufs.ko", "touch.ko"], "vendor_dlkm": ["touch.ko", "wifi.ko"]}


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                          check=True, capture_output=True, text=True).stdout


def make_repo(path, files):
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    git(path, "init", "-q")
    git(path, "add", "-A")
    git(path, "commit", "-q", "--no-gpg-sign", "-m", "x")
    return git(path, "rev-parse", "HEAD").strip()


def make_patch(repo, name, old, new):
    path = repo / name
    path.write_text(path.read_text().replace(old, new))
    text = git(repo, "diff")
    git(repo, "checkout", "-q", "--", ".")
    return "From: someone\nSubject: why\n---\n" + text


@pytest.fixture
def world(tmp_path):
    """A small source tree and a small copy of this project that changes it."""
    top, port = tmp_path / "top", tmp_path / "port"
    lines = "".join(f"line {i}\n" for i in range(20))
    core = make_repo(top / "system/core", {"rootdir/etc/hosts": "127.0.0.1       localhost\n::1             ip6-localhost\n", "a.cpp": lines})
    device = make_repo(top / "device/x", {"x.mk": lines, "radio/abl.txt": "firmware", "old.mk": "x"})
    for folder in ("manifest", "patches/system/core", "device/patches/device/x", "device/overlay/vendor/y", "hosts"):
        (port / folder).mkdir(parents=True)
    (port / "manifest/infiniti.xml").write_text(f'<manifest><project path="device/x" name="o/x" revision="{device}"/></manifest>')
    (port / "patches/pins.txt").write_text(f"# note\nsystem/core {core}\n")
    (port / "patches/system/core/0001-a.patch").write_text(make_patch(top / "system/core", "a.cpp", "line 9\n", "line nine\n"))
    (port / "device/patches/device/x/0001-b.patch").write_text(make_patch(top / "device/x", "x.mk", "line 3\n", ""))
    (port / "device/remove.txt").write_text("# note\ndevice/x radio\ndevice/x old.mk\n")
    (port / "device/overlay/vendor/y/Android.bp").write_text("extra")
    shutil.copy(ROOT / "device/apply.py", port / "device")
    shutil.copy(ROOT / "device/apply.sh", port / "device")
    shutil.copy(ROOT / "hosts/generate.py", port / "hosts")
    data = "".join(f"0.0.0.0 ad{i}.example.com\n" for i in range(6000)) + "0.0.0.0 bank.example.org\n"
    (port / "hosts/allow.txt").write_text("bank.example.org\n")
    (port / "hosts/sources.json").write_text(json.dumps({"repository": "o/r", "commit": "c", "lists": [
        {"path": "list", "sha256": hashlib.sha256(data.encode()).hexdigest(), "credit": "t"}]}))
    (top / a.HOSTS_SOURCES).mkdir(parents=True)
    (top / a.HOSTS_SOURCES / "list").write_text(data)
    uapi = top / "bionic/libc/kernel"
    for folder in ("uapi/linux", "uapi/asm-arm64", "android/uapi"):
        (uapi / folder).mkdir(parents=True)
    (uapi / "uapi/linux/types.h").write_text("bionic")
    return top, port


@pytest.fixture
def kernel(tmp_path):
    folder = tmp_path / "kernel"
    for sub in ("dtb", "modules/net", "include/linux"):
        (folder / sub).mkdir(parents=True)
    for name in ("Image", "dtbo.img", "dtb/a.dtb", "system_dlkm.modules.blocklist", "include/linux/types.h",
                 *(f"include/{h}" for h in a.NEEDED_HEADERS)):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(name)
    for name in ("zram", "ufs", "touch", "net/wifi", "spare"):
        (folder / f"modules/{name}.ko").write_text(name)
    for place, names in LISTS.items():
        (folder / f"modules.load.{place}").write_text("\n".join(names) + "\n")
    return folder


def run(port, *args):
    return subprocess.run(["bash", port / "device/apply.sh", *args], capture_output=True, text=True)


def test_whole_run_and_repeat(world, kernel):
    top, port = world
    results = []
    for _ in range(2):
        done = run(port, top, kernel)
        assert done.returncode == 0, done.stderr
        results.append({p.relative_to(top): p.read_bytes() for p in top.rglob("*") if p.is_file() and ".git" not in p.parts})
    assert results[0] == results[1]
    assert "line nine" in (top / "system/core/a.cpp").read_text()
    hosts = (top / "system/core/rootdir/etc/hosts").read_text()
    assert ":: ad1.example.com" in hosts and "bank.example.org" not in hosts
    assert not (top / "device/x/radio").exists() and not (top / "device/x/old.mk").exists()
    assert (top / "vendor/y/Android.bp").read_text() == "extra"
    out = top / a.KERNEL
    assert {p: {f.name for f in (out / p).iterdir()} for p in ("system_dlkm", "vendor_ramdisk", "vendor_dlkm")} == {
        "system_dlkm": {"zram.ko"}, "vendor_ramdisk": {"ufs.ko", "touch.ko"}, "vendor_dlkm": {"touch.ko", "wifi.ko", "spare.ko"}}
    headers = top / a.HEADERS / "include"
    assert (headers / "linux/msm_ipa.h").exists() and not (headers / "linux/types.h").exists()
    key = top / a.AVB_KEY
    assert key.stat().st_mode & 0o777 == 0o600 and b"PRIVATE" in key.read_bytes()


def test_stale_kernel_files_do_not_survive(world, kernel):
    top, port = world
    assert run(port, top, kernel).returncode == 0
    (kernel / "modules/spare.ko").unlink()
    assert run(port, top, kernel).returncode == 0
    assert not (top / a.KERNEL / "vendor_dlkm/spare.ko").exists()


def test_changed_port_is_applied_again_from_the_pinned_files(world):
    top, port = world
    assert run(port, "--patches-only", top).returncode == 0
    (port / "patches/system/core/0001-a.patch").unlink()
    (port / "device/remove.txt").write_text("device/x radio\n")
    assert run(port, "--patches-only", top).returncode == 0
    assert "line 9\n" in (top / "system/core/a.cpp").read_text() and (top / "device/x/old.mk").exists()


def refuse(world, message, kernel=None):
    top, port = world
    before = {r: a.snapshot(top / r) for r in ("system/core", "device/x")}
    done = run(port, *([top, kernel] if kernel else ["--patches-only", top]))
    assert done.returncode and message in done.stderr, done.stderr
    return before == {r: a.snapshot(top / r) for r in before}


def test_edited_files_are_refused_and_kept(world):
    (world[0] / "device/x/x.mk").write_text("mine")
    assert refuse(world, "not from this script")


def test_untracked_files_are_refused(world):
    (world[0] / "device/x/new").write_text("mine")
    assert refuse(world, "not from this script")


def test_wrong_commit_is_refused(world):
    git(world[0] / "device/x", "commit", "-q", "--no-gpg-sign", "--allow-empty", "-m", "y")
    assert refuse(world, "expected")


@pytest.mark.parametrize("old,new", [("line 9", "line 99"), ("line 0\n", "line 0\nmoved\n")])
def test_patch_that_does_not_fit_exactly_changes_nothing(world, old, new):
    top, port = world
    core = top / "system/core"
    (core / "a.cpp").write_text((core / "a.cpp").read_text().replace(old, new, 1))
    git(core, "commit", "-q", "--no-gpg-sign", "-a", "-m", "y")
    (port / "patches/pins.txt").write_text(f"system/core {git(core, 'rev-parse', 'HEAD')}")
    assert refuse(world, "do not apply exactly")


def test_second_patch_may_change_the_same_file(world):
    top, port = world
    repo = top / "device/x"
    first = (port / "device/patches/device/x/0001-b.patch").read_text()
    subprocess.run(["git", "-C", repo, "apply"], input=first, check=True, text=True)
    git(repo, "add", "-A")
    (repo / "x.mk").write_text((repo / "x.mk").read_text().replace("line 4\n", "line four\n"))
    (port / "device/patches/device/x/0002-c.patch").write_text("From: x\n---\n" + git(repo, "diff"))
    git(repo, "reset", "-q", "--hard")
    assert run(port, "--patches-only", top).returncode == 0
    text = (repo / "x.mk").read_text()
    assert "line 3\n" not in text and "line four\n" in text


def test_missing_firmware_folder_is_reported(world):
    (world[1] / "device/remove.txt").write_text("device/x nothing\n")
    assert refuse(world, "not there")


def test_unpinned_patch_is_refused(world):
    (world[1] / "patches/pins.txt").write_text("")
    assert refuse(world, "no pinned commit")


def test_tampered_blocklist_stops_before_changes(world):
    (world[0] / a.HOSTS_SOURCES / "list").write_text("0.0.0.0 x.com\n")
    assert refuse(world, "SHA-256")


@pytest.mark.parametrize("name", ["Image", "dtbo.img", "dtb/a.dtb", "modules.load.recovery", "include/linux/msm_ipa.h"])
def test_incomplete_kernel_is_refused(world, kernel, name):
    (kernel / name).unlink()
    refuse(world, "kernel folder lacks", kernel)


def test_unbuilt_and_repeated_drivers_are_refused(world, kernel):
    (kernel / "modules/copy").mkdir()
    (kernel / "modules/copy/ufs.ko").write_text("x")
    refuse(world, "two copies of ufs.ko", kernel)
    shutil.rmtree(kernel / "modules/copy")
    (kernel / "modules/ufs.ko").unlink()
    refuse(world, "not built", kernel)


def test_kernel_folder_is_required(world):
    assert "KERNEL_DIR" in run(world[1], world[0]).stderr


def test_project_files_are_consistent():
    work = a.plan(ROOT)
    assert "vendor/oneplus/infiniti" in work and set(a.FIRMWARE) <= set(a.removals(ROOT)[a.FIRMWARE_REPO])
    added = [line for p in (ROOT / "device/patches").rglob("*.patch") for line in p.read_text().splitlines()
             if line.startswith("+") and not line.startswith("+++")]
    text = "\n".join(added)
    assert "testkey" not in text and "--flags" not in text and "permissive" not in text and "setenforce" not in text
    for patch in (ROOT / "patches").rglob("*.patch"):
        head = patch.read_text().split("\n---\n")[0]
        assert head.startswith("From") and "Subject:" in head and "Licence:" in head and "Origin:" in head, patch


def test_every_patch_names_its_licence_and_source():
    heads = {str(p.relative_to(ROOT)): p.read_text(errors="replace").split("\n---\n")[0]
             for d in ("patches", "device/patches") for p in (ROOT / d).rglob("*.patch")}
    for name, head in heads.items():
        assert "Licence: " in head and "the same as the files" not in head, name
        if "Origin:" not in head:
            assert name.endswith(("0001-no-firmware.patch", "0001-no-esim-app.patch")), name
    assert "Licence: BSD" in heads["patches/prebuilts/misc/0001-drop-32-bit-protobuf.patch"]
    wlan = heads["patches/hardware/qcom/wlan/0001-use-qcacld-wifi-hal.patch"]
    assert all(x in wlan for x in ("Apache-2.0", "BSD", "legacy_not_a_contribution"))


def test_copied_selinux_rules_credit_lineageos():
    patch = (ROOT / "device/patches" / COMMON / "0001-graphene-base.patch").read_text()
    assert "own SELinux" not in patch
    files = [x for x in patch.split("diff --git ")[1:] if x.startswith("a/sepolicy/")]
    ours = {"hal_nfc_default.te", "property.te", "property_contexts"}
    assert len(files) == 11
    for text in files:
        name = text.split(" b/")[0].rsplit("/", 1)[1]
        assert "+# SPDX-License-Identifier: Apache-2.0" in text, name
        assert ("+# SPDX-FileCopyrightText: The LineageOS Project" in text) == (name not in ours), name


BUILT = set("boot dtbo init_boot odm product pvmfw recovery system system_dlkm system_ext vbmeta vbmeta_system "
            "vbmeta_vendor vendor vendor_boot vendor_dlkm".split())


COMMON = "device/oneplus/sm8850-common"
GUARD = "POSTINSTALL|arb|rollback|avb|vbmeta|verity|thermal|horae|charg|health|keymint|KmSet|weaver|assert|blocklist|neverallow|seccomp|persistentData|ota_"


def removed_lines(text):
    """Comments do nothing, so they do not count."""
    return [x[1:].strip() for x in text.splitlines() if x.startswith("-") and not re.match(r"---|-\s*(#|//)", x)]


# The one patch that may change the anti-rollback tool. tests/test_device_arb.py checks what the tool then does.
STRICTER = ROOT / "device/patches/hardware/qcom-caf/common/0002-anti-rollback-fail-closed.patch"


def other_patches():
    return [p.read_text() for p in (ROOT / "device/patches").rglob("*.patch") if p != STRICTER]


def test_only_the_tool_changes_in_the_stricter_check():
    text = STRICTER.read_text()
    assert re.findall(r"(?m)^diff --git a/(\S+)", text) == ["xbl_config_arb_check/main.cpp"]
    added = [x[1:] for x in text.splitlines() if x.startswith("+") and not x.startswith("+++")]
    assert not any("assuming everything is ok" in x for x in added) and sum("return EXIT_SUCCESS" in x for x in added) == 1


def test_update_keeps_the_anti_rollback_check():
    """LineageOS supplies the step and the tool, so our changes must leave both alone and add the access the tool needs."""
    removed = [x for text in other_patches() for x in removed_lines(text)]
    assert removed and not [x for x in removed if "arb_check" in x or "POSTINSTALL" in x or "FILESYSTEM_TYPE" in x]
    assert "arb_check" not in (ROOT / "device/remove.txt").read_text()
    rules = (ROOT / "device/patches" / COMMON / "0001-graphene-base.patch").read_text().split("b/sepolicy/vendor/postinstall.te\n")[-1].split("diff --git")[0]
    assert "+allow postinstall block_device:dir search;" in rules
    assert "+allow postinstall vendor_custom_ab_block_device:blk_file r_file_perms;" in rules


def undocumented(patches, notes):
    """Removed lines that look related to safety, unless the list in the notes names them."""
    section = notes.split("## Safety and security parts removed")[1].split("\n## ")[0]
    named = re.findall(r"`([^`]+)`", section)
    return sorted({x for text in patches for x in removed_lines(text) if re.search(GUARD, x, re.I) and not any(n in x for n in named)})


def test_every_safety_removal_is_in_the_notes():
    notes = (ROOT / "device/NOTES.md").read_text()
    deleted = "\n".join("-" + x for x in (ROOT / "device/remove.txt").read_text().splitlines() if not x.startswith("#"))
    patches = [deleted, *other_patches()]
    assert undocumented(patches, notes) == []
    lost = "-    POSTINSTALL_PATH_odm=bin/xbl_config_arb_check \\\n-    android.hardware.thermal-service.qti\n"
    assert len(undocumented([*patches, lost], notes)) == 2


def firmware_check():
    """The part of our firmware patch that stops a build, as a makefile."""
    repo, name = a.FIRMWARE_PATCH
    text = (ROOT / "device/patches" / repo / name).read_text()
    assert "\n-include vendor/oneplus/infiniti/BoardConfigVendor.mk\n" in text
    return "".join(x[1:] + "\n" for x in text.splitlines() if x.startswith("+") and not x.startswith("+++"))


def run_check(folder, partitions):
    (folder / "t.mk").write_text(f"AB_OTA_PARTITIONS := {' '.join(partitions)}\n{firmware_check()}all: ; @:\n")
    return subprocess.run(["make", "-f", "t.mk"], cwd=folder, capture_output=True, text=True)


def test_only_built_partitions_can_be_in_an_update(tmp_path):
    assert run_check(tmp_path, sorted(BUILT)).returncode == 0
    for name in ("abl", "xbl", "xbl_config", "modem", "engineering_cdt", "tz", "vendor_boot_a"):
        done = run_check(tmp_path, [*sorted(BUILT), name])
        assert done.returncode and f"Firmware must not be packaged: {name}" in done.stderr


@pytest.mark.parametrize("name", ["radio/abl.img", "Android.mk"])
def test_leftover_firmware_files_stop_the_build(tmp_path, name):
    path = tmp_path / "vendor/oneplus/infiniti" / name
    path.parent.mkdir(parents=True)
    path.write_text("x")
    assert "must be deleted first" in run_check(tmp_path, BUILT).stderr


def test_no_patch_adds_firmware_back():
    for patch in (ROOT / "device/patches").rglob("*.patch"):
        for line in patch.read_text().splitlines():
            if line.startswith("+"):
                assert "add-radio-file" not in line and "BoardConfigVendor" not in line and "AB_OTA_PARTITIONS +" not in line
    overlay = [p.name for p in (ROOT / "device/overlay").rglob("*") if p.is_file()]
    assert overlay == ["Android.bp"]


def test_firmware_only_on_plain_lineageos(tmp_path):
    """The real patch on a tree with nothing of ours, then a second run."""
    top, port = tmp_path / "lineage", tmp_path / "port"
    repo, name = a.FIRMWARE_PATCH
    original = [x[1:] for x in (ROOT / "device/patches" / repo / name).read_text().split("\n@@")[1].splitlines()[1:]
                if x[:1] in (" ", "-")]
    start = 33 - len(original)
    first = make_repo(top / repo, {"BoardConfig.mk": "".join(f"# {i}\n" for i in range(start)) + "\n".join(original) + "\n", "other.mk": "x"})
    second = make_repo(top / a.FIRMWARE_REPO, {"radio/abl.img": "x", "Android.mk": "x", "BoardConfigVendor.mk": "x", "infiniti-vendor.mk": "x"})
    for part in ("device", "patches", "manifest"):
        shutil.copytree(ROOT / part, port / part)
    text = (port / "manifest/infiniti.xml").read_text()
    for path, commit in ((repo, first), (a.FIRMWARE_REPO, second)):
        text = text.replace(a.pins(ROOT)[path], commit)
    (port / "manifest/infiniti.xml").write_text(text)
    for _ in range(2):
        done = run(port, "--firmware-only", top)
        assert done.returncode == 0, done.stderr
        assert "INFINITI_BUILT_PARTITIONS" in (top / repo / "BoardConfig.mk").read_text()
        assert [p.name for p in (top / a.FIRMWARE_REPO).iterdir() if p.name != ".git"] == ["infiniti-vendor.mk"]
        assert sorted(p.name for p in top.iterdir()) == [a.STATE, "device", "vendor"]


@pytest.mark.skipif(not os.environ.get("PORT_TREE"), reason="PORT_TREE must point to a source tree after apply.py")
def test_real_product_makefiles(tmp_path):
    """Needs only the added repositories. Checks the variables that decide what is built."""
    top = Path(os.environ["PORT_TREE"])
    (tmp_path / "key").write_text("")
    for place in ("system_dlkm", "vendor_dlkm", "vendor_ramdisk"):
        (tmp_path / place).mkdir()
        (tmp_path / place / "a.ko").write_text("")
    (tmp_path / "modules.load.system_dlkm").write_text("a.ko\n")

    def make(*args):
        return subprocess.run(["make", "-f", ROOT / "device/lint_product.mk", f"INFINITI_KERNEL_DIR={tmp_path}", *args], cwd=top, capture_output=True, text=True)
    done = make(f"INFINITI_AVB_KEY={tmp_path / 'key'}")
    assert done.returncode == 0, done.stderr
    values = dict(x.split("=", 1) for x in done.stdout.splitlines() if "=" in x)
    partitions = set(values["AB_OTA_PARTITIONS"].split())
    assert partitions == BUILT
    assert "BOARD_AVB_MAKE_VBMETA_IMAGE_ARGS" not in values and "TARGET_2ND_ARCH" not in values
    packages = {x[4:].strip() for x in done.stdout.splitlines() if x.startswith("PKG ")}
    assert not {p for p in packages if any(w in p.lower() for w in ("wfd", "trustedui", "euicc", "qcc_", "lineage", "ifaa"))}
    assert {"android.hardware.power-service-qti", "android.hardware.nfc2-service.nxp"} <= packages
    step = {"RUN_POSTINSTALL_odm=true", "POSTINSTALL_PATH_odm=bin/xbl_config_arb_check", "FILESYSTEM_TYPE_odm=erofs", "POSTINSTALL_OPTIONAL_odm=false"}
    assert step <= set(values["AB_OTA_POSTINSTALL_CONFIG"].split()) and "xbl_config_arb_check" in packages
    module = (top / "hardware/qcom-caf/common/xbl_config_arb_check/Android.bp").read_text()
    assert 'name: "xbl_config_arb_check"' in module and "device_specific: true" in module
    own = ("device/oneplus", "hardware/oplus", "hardware/qcom-caf", "vendor/qcom")
    copied = [x[5:].split(":")[0] for x in done.stdout.splitlines() if x.startswith("COPY ")]
    assert [c for c in copied if c.startswith(own) and not (top / c).exists()] == []
    assert "Run device/apply.sh" in make("INFINITI_AVB_KEY=absent").stderr
