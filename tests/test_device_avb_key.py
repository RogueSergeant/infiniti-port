"""A release still signed with the throwaway build key must fail the release check. Needs the checks branch."""
import pathlib
import shutil
import subprocess
import sys

import pytest

rf = pytest.importorskip("release_files", reason="release checks are not merged here")
import check_avb  # noqa: E402  (release_files adds scripts/ to the path)

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "device"))
import apply  # noqa: E402


@pytest.fixture(scope="module")
def build_keys(tmp_path_factory, avbtool):
    """The key exactly as apply.py makes it."""
    top = tmp_path_factory.mktemp("tree")
    apply.make_avb_key(top)
    folder = top / "keys"
    folder.mkdir()
    shutil.copy(top / apply.AVB_KEY, folder / "avb.pem")
    subprocess.run([sys.executable, avbtool, "extract_public_key", "--key", folder / "avb.pem",
                    "--output", folder / "avb_pkmd.bin"], check=True)
    return folder


@pytest.fixture(scope="module")
def signed(tmp_path_factory, keys, build_keys, avbtool):
    top = tmp_path_factory.mktemp("signed")
    return {"ours": rf.make_images(top / "ours", keys, avbtool), "build": rf.make_images(top / "build", build_keys, avbtool)}


def problems(images, keys, avbtool):
    return check_avb.check(images, avbtool, keys / "avb_pkmd.bin")


def test_our_key_passes(signed, keys, avbtool):
    assert problems(signed["ours"], keys, avbtool) == []


def test_unsigned_release_fails(signed, keys, avbtool):
    found = "\n".join(problems(signed["build"], keys, avbtool))
    for name in ("vbmeta", *rf.CHAINS):
        assert f"{name}: signed with an unknown key" in found
    for name in rf.CHAINS:
        assert f"{name}: vbmeta trusts a key that is not ours" in found
    assert "pvmfw: does not contain our key" in found


@pytest.mark.parametrize("name", ["vbmeta", *rf.CHAINS])
def test_one_image_left_on_the_build_key_fails(signed, keys, avbtool, tmp_path, name):
    images = shutil.copytree(signed["ours"], tmp_path / "images")
    shutil.copy(signed["build"] / f"{name}.img", images)
    assert any(p.startswith(f"{name}: signed with an unknown key") for p in problems(images, keys, avbtool))
