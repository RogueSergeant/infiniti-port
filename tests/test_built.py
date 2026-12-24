"""Drivers and device trees in the finished system must be exactly those of our kernel build."""
import pathlib
import shutil
import struct
import subprocess

import pytest

import check_built
import release_files as rf

DRIVER = "VENDOR_DLKM/lib/modules/touch-panel.ko"
LLVM = next((p for p in (pathlib.Path("/opt/homebrew/opt/llvm/bin"), pathlib.Path("/usr/lib/llvm-18/bin")) if (p / "clang").exists()), None)


def check(release):
    return "\n".join(check_built.check(release / "target", release / "kernel", release / "source"))


def test_good_release_passes(release):
    assert check(release) == ""


@pytest.mark.parametrize("name", [DRIVER, "VENDOR_BOOT/RAMDISK/lib/modules/bus.ko", "SYSTEM_DLKM/lib/modules/bus.ko"])
def test_one_changed_byte_in_a_driver(release, name):
    """Same name, version and symbol checksums, so nothing else would notice."""
    data = bytearray((release / "target" / name).read_bytes())
    data[-1] ^= 1
    (release / "target" / name).write_bytes(data)
    assert f"{name}: not the driver from our kernel build" in check(release)


def test_only_vendor_drivers_may_be_stripped(release):
    path = release / "target/SYSTEM_DLKM/lib/modules/bus.ko"
    path.write_bytes(path.read_bytes().removesuffix(rf.SIGNATURE))
    assert "SYSTEM_DLKM/lib/modules/bus.ko: not the driver" in check(release)
    shutil.copy(release / "kernel/modules/touch-panel.ko", release / "target" / DRIVER)
    assert f"{DRIVER}: not the driver" in check(release)


def test_driver_we_did_not_build_or_in_a_strange_place(release):
    (release / "target/VENDOR/lib/modules").mkdir(parents=True)
    shutil.copy(release / "kernel/modules/bus.ko", release / "target/VENDOR/lib/modules/bus.ko")
    shutil.copy(release / "kernel/modules/bus.ko", release / "target/VENDOR_DLKM/lib/modules/extra.ko")
    found = check(release)
    assert "VENDOR/lib/modules/bus.ko: drivers are not expected here" in found and "extra.ko: not in our kernel build" in found


@pytest.mark.parametrize("break_it", [
    lambda s: (s / "out/soong/make_vars-infiniti.mk").unlink(),
    lambda s: (s / "out/soong/make_vars-infiniti.mk").write_text("SOONG_CLANG := x\n"),
    lambda s: (s / "prebuilts/clang/bin/llvm-strip").unlink(),
    lambda s: (s / "prebuilts/clang/bin/llvm-strip").write_text("#!/bin/sh\nexit 1\n"),
])
def test_fails_clearly_without_the_strip_tool(release, break_it):
    break_it(release / "source")
    found = check(release)
    assert "cannot compare the vendor drivers" in found and "does not mean that they are wrong" in found


def test_explains_a_likely_false_alarm(release):
    """Every stripped driver differs, but the copied ones are right: probably the build does something we do not know of."""
    for folder in ("VENDOR_DLKM", "VENDOR_BOOT"):
        for path in (release / "target" / folder).rglob("*.ko"):
            path.write_bytes(path.read_bytes() + b"x")
    assert "may be a false alarm" in check(release)
    good = release / "target/VENDOR_BOOT/RAMDISK/lib/modules/bus.ko"
    good.write_bytes((release / "kernel/modules/bus.ko").read_bytes().removesuffix(rf.SIGNATURE))
    assert "false alarm" not in check(release)


def rewrite(release, name, data):
    (release / f"target/IMAGES/{name}.img").write_bytes(data)


def test_device_trees(release):
    one, two = rf.TREES["canoe.dtb"], rf.TREES["canoe-v2.dtb"]
    for tree in (b"", one + two, two, two + one + b"x"):  # the build joins them in name order
        rewrite(release, "vendor_boot", rf.make_vendor_boot(dtb=tree))
        assert "vendor_boot: not the device trees from our kernel build" in check(release)
    rewrite(release, "vendor_boot", b"junk")
    assert "vendor_boot: cannot read" in check(release)


def old_image(tree):
    head = b"ANDROID!" + struct.pack("<10I", 0, 0, 0, 0, 0, 0, 0, 4096, 2, 0)
    return rf.pages(head.ljust(1648, b"\0") + struct.pack("<I", len(tree)), tree)


@pytest.mark.parametrize("name", ["boot", "recovery"])
def test_device_trees_in_an_older_kind_of_startup_image(release, name):
    rewrite(release, name, old_image(rf.TREES["canoe-v2.dtb"] + rf.TREES["canoe.dtb"]))
    assert check(release) == ""
    rewrite(release, name, old_image(b"other"))
    assert f"{name}: not the device trees" in check(release)


def test_device_tree_overlays(release, avbtool, keys):
    path = release / "target/IMAGES/dtbo.img"

    def sign(data):
        path.write_bytes(data)
        rf.run("python3", avbtool, "add_hash_footer", "--image", path, "--partition_name", "dtbo", "--partition_size", 1 << 20,
               "--key", keys / "avb.pem", "--algorithm", "SHA256_RSA4096")
        return check(release)

    for changed in (rf.DTBO[:-1] + b"x", rf.DTBO + b"x", rf.DTBO[:-1], b"other" * 100):
        assert "dtbo: not the one from our kernel build" in sign(changed)
    assert sign(rf.DTBO) == ""
    data = bytearray(path.read_bytes())
    path.write_bytes(data[:-64])
    assert "dtbo: has no verified boot footer" in check(release)
    # A length that is not a whole number of blocks is padded with zeros. Nothing else may hide there.
    (release / "kernel/dtbo.img").write_bytes(rf.DTBO + b"abc")
    assert sign(rf.DTBO + b"abc") == ""
    data = bytearray(path.read_bytes())
    data[len(rf.DTBO) + 10] = 1
    path.write_bytes(data)
    assert "dtbo: not the one" in check(release)


def test_overlays_that_already_had_a_footer(release, avbtool, keys):
    """avbtool replaces an existing footer, so it is not part of the contents."""
    rf.run("python3", avbtool, "add_hash_footer", "--image", release / "kernel/dtbo.img", "--partition_name", "dtbo", "--partition_size", 1 << 20)
    assert check(release) == ""


@pytest.mark.parametrize("name", ["dtbo.img", "dtb/canoe.dtb"])
def test_incomplete_kernel_folder(release, name):
    (release / "kernel" / name).unlink()
    assert check(release) != ""


@pytest.mark.skipif(LLVM is None, reason="needs clang and llvm-strip")
def test_with_the_real_strip_tool(release, tmp_path):
    source = tmp_path / "x.c"
    source.write_text('static int secret = 5;\nint number(int a) { return a * secret++; }\n__attribute__((section(".modinfo"))) char i[] = "name=x";\n')
    built = release / "kernel/modules/touch-panel.ko"
    subprocess.run([LLVM / "clang", "--target=aarch64-linux-gnu", "-g", "-O1", "-c", source, "-o", built], check=True)
    plain = built.read_bytes()
    built.write_bytes(plain + rf.SIGNATURE)
    tool = release / "source/prebuilts/clang/bin/llvm-strip"
    tool.unlink()
    tool.symlink_to(LLVM / "llvm-strip")
    shipped = [release / "target" / DRIVER, release / "target/VENDOR_BOOT/RAMDISK/lib/modules/touch-panel.ko"]
    for path in shipped:
        subprocess.run([tool, "-o", path, "--strip-debug", built], check=True)
    assert b".debug_info" in plain and b".debug_info" not in shipped[0].read_bytes() and rf.SIGNATURE not in shipped[0].read_bytes()
    bus = release / "kernel/modules/bus.ko"
    subprocess.run([tool, "-o", release / "target/VENDOR_BOOT/RAMDISK/lib/modules/bus.ko", "--strip-debug", bus], check=True)
    assert check(release) == ""
    # One different instruction or value must be noticed.
    source.write_text(source.read_text().replace("5", "6"))
    subprocess.run([LLVM / "clang", "--target=aarch64-linux-gnu", "-g", "-O1", "-c", source, "-o", tmp_path / "other.ko"], check=True)
    subprocess.run([tool, "-o", shipped[0], "--strip-debug", tmp_path / "other.ko"], check=True)
    assert f"{DRIVER}: not the driver" in check(release)
