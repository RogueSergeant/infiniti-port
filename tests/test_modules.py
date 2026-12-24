import pytest

import release_files as rf
import check_modules as cm
import elf64


@pytest.fixture
def kernel(tmp_path):
    return rf.make_kernel(tmp_path / "kernel")


def problems(kernel, *args):
    return "\n".join(cm.check(kernel, *args)[0])


def write(kernel, name, *args, **options):
    (kernel / "modules" / name).write_bytes(rf.make_module(name.removesuffix(".ko"), *args, **options))


def test_reader_understands_a_module():
    module = elf64.Elf(rf.make_module("a", ["x"], "b,c", crcs={"x": 5}, weak=["w"], long_versions={"L" * 60: 7}))
    assert module.modinfo()["depends"] == ["b,c"]
    assert list(module.symbols()) == [("x", 0, False), ("w", 0, True)]
    assert module.versions() == {"x": 5, "L" * 60: 7}


@pytest.mark.parametrize("data", [b"", b"text", b"\x7fELF\x01\x01" + bytes(60)])
def test_reader_rejects_other_files(data):
    with pytest.raises(ValueError):
        elf64.Elf(data)


def test_complete_build_passes(kernel):
    assert cm.check(kernel, kernel) == ([], 2)


def test_missing_driver(kernel):
    (kernel / "modules/touch-panel.ko").unlink()
    assert "touch-panel.ko was not built" in problems(kernel)


def test_no_drivers(kernel):
    for path in (kernel / "modules").iterdir():
        path.unlink()
    assert "no drivers found" in problems(kernel)


def test_missing_symbol(kernel):
    write(kernel, "bus.ko", ["printk", "gone"], crcs={"printk": 0x11})
    assert "missing symbol gone" in problems(kernel)


def test_missing_symbol_with_only_a_checksum(kernel):
    write(kernel, "bus.ko", ["printk"], crcs={"printk": 0x11, "gone": 1})
    assert problems(kernel).count("missing symbol gone") == 1


def test_optional_symbol_may_be_missing(kernel):
    write(kernel, "bus.ko", ["printk"], crcs={"printk": 0x11}, weak=["gone"])
    assert problems(kernel) == ""


def test_checksum_mismatch(kernel):
    write(kernel, "bus.ko", ["printk"], crcs={"printk": 0x99})
    assert "checksum mismatch for printk" in problems(kernel)


def test_missing_checksum(kernel):
    write(kernel, "bus.ko", ["printk"])
    assert "no checksum for printk" in problems(kernel)


def test_long_rust_names(kernel):
    name = "_R" + "n" * 70
    with (kernel / "Module.symvers").open("a") as f:
        f.write(f"0x00000033\t{name}\tvmlinux\tEXPORT_SYMBOL_GPL\t\n")
    write(kernel, "bus.ko", ["printk", name], crcs={"printk": 0x11})
    assert problems(kernel) == ""
    write(kernel, "bus.ko", ["printk", name], crcs={"printk": 0x11}, long_versions={name: 0x44})
    assert "checksum mismatch" in problems(kernel)
    write(kernel, "bus.ko", ["printk", name + "x"], crcs={"printk": 0x11})
    assert "missing symbol" in problems(kernel)


def test_other_kernel(kernel):
    write(kernel, "bus.ko", ["printk"], crcs={"printk": 0x11}, release="6.12.69-stock")
    assert "built for 6.12.69-stock" in problems(kernel)


def test_dependency_not_available(kernel):
    (kernel / "modules.load.recovery").write_text("touch-panel.ko\n")
    assert "recovery: touch-panel.ko needs bus" in problems(kernel)


def test_changed_load_order(kernel, tmp_path):
    expected = tmp_path / "expected"
    expected.mkdir()
    for path in kernel.glob("modules.load.*"):
        (expected / path.name).write_text(path.read_text())
    (kernel / "modules.load.recovery").write_text("touch-panel.ko\nbus.ko\n")
    assert "recovery: drivers or load order differ" in problems(kernel, expected)


def test_listed_twice_missing_list_and_damaged_driver(kernel):
    (kernel / "modules.load.vendor_boot").write_text("bus.ko\nbus.ko\n")
    (kernel / "modules.load.system_dlkm").unlink()
    (kernel / "modules/bus.ko").write_bytes((kernel / "modules/bus.ko").read_bytes()[:200])
    found = problems(kernel)
    assert "listed 2 times" in found and "modules.load.system_dlkm is missing" in found and "bus.ko: unreadable" in found


def test_final_drivers(release):
    top, lists, kernel = release / "target", release / "lists", release / "kernel"
    assert cm.check_final(top, lists, kernel) == []
    (top / "VENDOR_BOOT/RAMDISK/lib/modules/modules.load.recovery").write_text("touch-panel.ko\nbus.ko\n")
    (top / "VENDOR_DLKM/lib/modules/touch-panel.ko").unlink()
    (top / "SYSTEM_DLKM/lib/modules/bus.ko").write_bytes(rf.make_module("bus", release="6.12.69-stock"))
    (top / "VENDOR_DLKM/lib/modules/extra.ko").write_bytes(rf.make_module("extra"))
    found = "\n".join(cm.check_final(top, lists, kernel))
    for text in ("load order differ", "touch-panel.ko is missing", "bus.ko: built for 6.12.69-stock", "extra.ko: not from our kernel"):
        assert text in found


def test_drivers_from_another_stage_in_the_final_system(release):
    """Our kernel stages share a version and symbol names, so only the checksums tell their drivers apart."""
    top, lists, kernel = release / "target", release / "lists", release / "kernel"
    (top / "VENDOR_DLKM/lib/modules/touch-panel.ko").write_bytes(
        rf.make_module("touch_panel", ["printk", "bus_read"], "bus", crcs={"printk": 0x99, "bus_read": 0x22}))
    assert cm.check_final(top, lists, kernel) == ["VENDOR_DLKM/lib/modules/touch-panel.ko: checksum mismatch for printk"]
