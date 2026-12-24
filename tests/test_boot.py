import os
import pathlib
import shutil
import struct
import subprocess
import zlib

import pytest

import release_files as rf
import check_boot as cb

KERNEL = rf.make_image()


def gzip(data):
    packer = zlib.compressobj(wbits=31)
    return packer.compress(data) + packer.flush()


def lz4(data, *options):
    return subprocess.run(["lz4", "-c", *options], input=data, capture_output=True, check=True).stdout


def old_boot(kernel, version, page=2048, cmdline=b""):
    head = b"ANDROID!" + struct.pack("<8I", len(kernel), 0, 0, 0, 0, 0, 0, page) + struct.pack("<I", version)
    head = (head.ljust(64, b"\0") + cmdline).ljust(page, b"\0")
    return head + kernel + bytes(-len(kernel) % page)


@pytest.fixture
def images(tmp_path):
    for name in ("recovery", "init_boot"):
        (tmp_path / f"{name}.img").write_bytes(rf.make_boot(ramdisk=b"x"))
    (tmp_path / "boot.img").write_bytes(rf.make_boot(KERNEL))
    (tmp_path / "vendor_boot.img").write_bytes(rf.make_vendor_boot())
    (tmp_path / "Image").write_bytes(KERNEL)
    return tmp_path


def problems(images):
    return "\n".join(cb.check_kernels(images, images / "Image"))


@pytest.mark.parametrize("data", [rf.make_boot(KERNEL), old_boot(KERNEL, 0), old_boot(KERNEL, 1), old_boot(KERNEL, 2, 4096), rf.make_boot(gzip(KERNEL))])
def test_same_kernel_in_every_layout(images, data):
    (images / "boot.img").write_bytes(data)
    (images / "recovery.img").write_bytes(data)
    assert problems(images) == ""


@pytest.mark.skipif(not shutil.which("lz4"), reason="needs lz4")
@pytest.mark.parametrize("options", [[], ["-l"]])
def test_lz4_kernel(images, options):
    (images / "boot.img").write_bytes(rf.make_boot(lz4(KERNEL, *options)))
    assert problems(images) == ""
    (images / "boot.img").write_bytes(rf.make_boot(lz4(KERNEL, *options)[:40]))
    assert "boot: cannot read its kernel" in problems(images)


@pytest.mark.parametrize("name", ["boot", "recovery", "init_boot"])
def test_other_kernel(images, name):
    """Stage A and an old stage C both differ from this build's Image."""
    for other in (rf.make_image(39), rf.make_image(extra=b"older build")):
        (images / f"{name}.img").write_bytes(rf.make_boot(other))
        assert f"{name}: holds a different kernel" in problems(images)


def changed(at, value):
    data = bytearray(rf.make_boot(KERNEL))
    data[at:at + len(value)] = value
    return bytes(data)


@pytest.mark.parametrize("data", [
    b"", b"ANDROID!", changed(0, b"BROKEN!!"), changed(8, struct.pack("<I", 1 << 30)), changed(20, struct.pack("<I", 7)),
    changed(40, struct.pack("<I", 9)), changed(40, struct.pack("<I", 0)), rf.make_boot(KERNEL)[:5000], rf.make_boot(b"junk" * 100), rf.make_boot(),
    rf.make_boot(gzip(KERNEL)[:50]), rf.make_boot(gzip(b"junk" * 100)),
])
def test_damaged_boot_image(images, data):
    (images / "boot.img").write_bytes(data)
    assert "boot: cannot read its kernel" in problems(images)


def test_missing_files(images):
    (images / "boot.img").unlink()
    (images / "recovery.img").unlink()
    assert "boot: cannot read" in problems(images) and "recovery: cannot read" in problems(images)
    (images / "Image").write_bytes(b"junk" * 100)
    assert "not an arm64 kernel" in problems(images)


def options(images, **kind):
    return "\n".join(cb.check_options(images, **kind))


@pytest.mark.parametrize("text", [b"enforcing=0", b"a=1 enforcing=0", b"selinux=0", b"androidboot.selinux=permissive", b'androidboot.selinux = "permissive"'])
def test_options_that_turn_selinux_off(images, text):
    assert options(images) == ""
    for name, data in (("boot", rf.make_boot(KERNEL, text)), ("recovery", rf.make_boot(b"", text)), ("vendor_boot", rf.make_vendor_boot(text)),
                       ("vendor_boot", rf.make_vendor_boot(bootconfig=b"a=b\n" + text)), ("vendor_boot", rf.make_vendor_boot(dtb=b"tree\0" + text)),
                       ("boot", old_boot(KERNEL, 2, cmdline=text)), ("dtbo", b"tree\0" + text)):
        before = (images / f"{name}.img").read_bytes() if (images / f"{name}.img").exists() else b""
        (images / f"{name}.img").write_bytes(data)
        assert f"{name}: start options turn SELinux off" in options(images)
        (images / f"{name}.img").write_bytes(before)


def test_similar_options_are_fine(images):
    (images / "boot.img").write_bytes(rf.make_boot(KERNEL, b"enforcing=1 audit.enforcing=0 noselinux=0 androidboot.selinux=enforcing"))
    assert options(images) == ""


def test_help_text_inside_the_kernel_is_not_an_option(images):
    (images / "boot.img").write_bytes(rf.make_boot(KERNEL + b"use selinux=0 on the kernel cmdline"))
    assert options(images) == ""


def test_build_kind(images):
    (images / "vendor_boot.img").write_bytes(rf.make_vendor_boot(b"buildvariant=userdebug"))
    assert "say this is a userdebug build" in options(images) and options(images, kind="userdebug") == ""


@pytest.mark.skipif("STOCK_IMAGES" not in os.environ, reason="STOCK_IMAGES must point to OnePlus's images")
def test_real_oneplus_images(tmp_path):
    stock = pathlib.Path(os.environ["STOCK_IMAGES"])
    kernel = cb.read_kernel(stock / "boot.img")
    assert len(kernel) > 20_000_000 and b"Linux version 6.12." in kernel
    (tmp_path / "Image").write_bytes(kernel)
    assert cb.check_kernels(stock, tmp_path / "Image") == [] and cb.check_options(stock) == []
    (tmp_path / "Image").write_bytes(kernel[:-1] + b"x")
    assert cb.check_kernels(stock, tmp_path / "Image") == ["boot: holds a different kernel from the one we built"]
