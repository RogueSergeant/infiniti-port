"""The three parts of the project must fit together. Runs once kernel/, device/ and scripts/ are in one folder."""
import re
import sys

import pytest

import release_files as rf

if not all((rf.ROOT / p).exists() for p in ("kernel/collect.py", "device/apply.py", "tests/test_kernel_scripts.py")):
    pytest.skip("kernel/ and device/ are on other branches", allow_module_level=True)

from test_kernel_scripts import dist, run_collect  # noqa: E402, F401

sys.path.insert(0, str(rf.ROOT / "device"))
import apply  # noqa: E402


def expected_by_build():
    """The names that build.sh requires after each kernel stage."""
    text = (rf.ROOT / "scripts/build.sh").read_text()
    names = re.search(r"for file in (Image .*?); do", text, re.S)[1].replace("\\\n", " ")
    prefix, choices = re.search(r"(\S+)\{(.*)\}", names).groups()
    return set(names.split()[:-1]) | {prefix + c for c in choices.split(",")}


def read_by_device(tmp_path):
    """What device/apply.py asks for, from its own complaint about an empty folder."""
    (tmp_path / "empty").mkdir()
    with pytest.raises(apply.ApplyError) as error:
        apply.import_kernel(tmp_path / "top", tmp_path / "empty")
    names = {n.split("/")[0] for n in re.findall(r"'([^']+)'", str(error.value))}
    return names | {"dtb", "modules"}


def test_kernel_output_covers_what_the_others_read(dist, tmp_path):  # noqa: F811
    result = run_collect(dist)
    assert result.returncode == 0, result.stderr
    written = {p.name for p in dist[-1].iterdir()}
    needed = read_by_device(tmp_path)
    assert len(needed) >= 10
    assert needed <= expected_by_build() <= written


def test_same_partitions_everywhere():
    import check_avb
    patch = (rf.ROOT / "device/patches/device/oneplus/infiniti/0001-no-firmware.patch").read_text()
    text = re.search(r"INFINITI_BUILT_PARTITIONS :=(.*?)\n\+\s*\n?\+?if", patch, re.S)[1]
    assert set(re.findall(r"[a-z_]+", text)) == set(check_avb.BASELINE["our_partitions"])


def test_lineage_and_our_build_use_the_same_device_versions():
    import xml.etree.ElementTree as ET
    ours = {p.get("path"): p.get("revision") for p in ET.parse(rf.ROOT / "manifest/infiniti.xml").iter("project")}
    theirs = {p.get("path"): p.get("revision") for name in ("lineage_sources.xml", "lineage_vendor.xml")
              for p in ET.parse(rf.ROOT / "scripts" / name).iter("project")}
    for path in ("device/oneplus/infiniti", "device/oneplus/sm8850-common", "vendor/oneplus/infiniti", "vendor/oneplus/sm8850-common"):
        assert ours[path] == theirs[path]
