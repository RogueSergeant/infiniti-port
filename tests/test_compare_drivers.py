"""The first-start check: which drivers should be loaded and are not."""
import shutil
import subprocess
import sys

import pytest

import release_files as rf

STOCK = rf.ROOT / "kernel/baseline"
BLOCKED = "# comment\n\nblocklist zram\nblocklist can-raw\n"


def names(path):
    return [line.rsplit("/", 1)[-1].removesuffix(".ko").replace("-", "_") for line in path.read_text().splitlines() if line.strip()]


@pytest.fixture
def work(tmp_path):
    """Our lists are stock's, minus one driver, so the only differences are those each test makes."""
    kernel, tree = tmp_path / "kernel-C", tmp_path / "grapheneos/device/oneplus/sm8850-common"
    kernel.mkdir()
    tree.mkdir(parents=True)
    for place in ("system_dlkm", "vendor_boot", "vendor_dlkm"):
        shutil.copy(STOCK / f"{place}.modules.load", kernel / f"modules.load.{place}")
    path = kernel / "modules.load.vendor_dlkm"
    path.write_text("".join(line for line in path.read_text().splitlines(True) if "oplus_icc_mcu" not in line) + "ours-only.ko\n")
    (kernel / "system_dlkm.modules.blocklist").write_text(BLOCKED)
    (tree / "modules.blocklist").write_text("blocklist slc_perfmon\n")
    return tmp_path


def loaded(work, *absent):
    found = {n for place in ("system_dlkm", "vendor_boot", "vendor_dlkm") for n in names(work / f"kernel-C/modules.load.{place}")}
    assert set(absent) <= found, "the test must remove drivers that are really listed"
    return "".join(f"{n} 16384 0 - Live 0x0000000000000000 (OE)\n" for n in sorted(found - set(absent)))


def compare(work, text):
    return subprocess.run([sys.executable, rf.ROOT / "scripts/compare_drivers.py", work], input=text, capture_output=True, text=True)


def test_nothing_is_missing(work):
    """Drivers only stock has, or only we have, are not reported."""
    result = compare(work, loaded(work, "ours_only"))
    assert result.returncode == 0 and "Every driver" in result.stdout and "oplus_icc_mcu" not in result.stdout


def test_missing_drivers_are_named(work):
    result = compare(work, loaded(work, "msm_video", "ufs_qcom"))
    assert result.returncode == 1 and result.stdout.splitlines()[-2:] == ["msm_video", "ufs_qcom"]


def test_drivers_that_must_not_load_are_not_reported(work):
    """Left out by us, blocked in the device tree, and blocked in system_dlkm."""
    assert compare(work, loaded(work, "ipclite_test", "slc_perfmon", "can_raw")).returncode == 0


def test_system_blocklist_does_not_hide_the_vendor_copy(work):
    """system_dlkm blocks Google's zram because the phone loads its own."""
    path = work / "kernel-C/modules.load.vendor_dlkm"
    if "zram" not in names(path):
        path.write_text(path.read_text() + "zram.ko\n")
    result = compare(work, loaded(work, "zram"))
    assert result.returncode == 1 and result.stdout.splitlines()[-1] == "zram"


@pytest.mark.parametrize("text", ["", "cat: /proc/modules: Permission denied\n", "msm_video 16384 0 - Live 0x0 (OE)\n"])
def test_a_refused_or_cut_short_reading_is_not_a_result(work, text):
    result = compare(work, text)
    assert result.returncode not in (0, 1) and "could not be read" in result.stderr and result.stdout == ""


@pytest.mark.parametrize("name", ["kernel-C/modules.load.vendor_boot", "kernel-C/system_dlkm.modules.blocklist",
                                  "grapheneos/device/oneplus/sm8850-common/modules.blocklist"])
def test_missing_list_is_not_a_result(work, name):
    text = loaded(work)
    (work / name).unlink()
    result = compare(work, text)
    assert result.returncode == 2 and name.rsplit("/", 1)[-1] in result.stderr
