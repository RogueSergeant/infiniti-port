import shutil

import pytest

import release_files as rf


@pytest.fixture(scope="session")
def avbtool():
    return rf.get_avbtool()


@pytest.fixture(scope="session")
def keys(tmp_path_factory, avbtool):
    return rf.make_plain_keys(tmp_path_factory.mktemp("k") / "keys", avbtool)


@pytest.fixture(scope="session")
def other_keys(tmp_path_factory, avbtool):
    return rf.make_plain_keys(tmp_path_factory.mktemp("k") / "other", avbtool)


@pytest.fixture(scope="session")
def good(tmp_path_factory, keys, avbtool):
    """A complete, correct set of release files. Copy before breaking anything."""
    top = tmp_path_factory.mktemp("good")
    kernel = rf.make_kernel(top / "kernel")
    images = rf.make_images(top / "images", keys, avbtool)
    rf.make_target_files(top / "target", keys, images, kernel, avbtool)
    rf.make_signed(top / "signed", top / "target", images, keys)
    rf.make_lineage_lists(top / "lists", kernel)
    rf.make_source(top / "source")
    return top


@pytest.fixture
def release(good, tmp_path):
    shutil.copytree(good, tmp_path / "release")
    return tmp_path / "release"
