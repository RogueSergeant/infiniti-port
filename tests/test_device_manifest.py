import importlib.util
import json
import subprocess
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("manifest_verify", ROOT / "manifest/verify.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)


def project(path="a/b", revision="0" * 40, upstream="refs/heads/main"):
    return {"path": path, "name": "o/r", "revision": revision, "upstream": upstream}


def test_real_manifest_is_fully_pinned_and_has_no_lineage_product():
    projects, dests = v.parse((ROOT / "manifest/infiniti.xml").read_text())
    assert v.pin_errors(projects) == [] and v.clashes(projects, dests, [], []) == []
    paths = {p["path"] for p in projects}
    assert not {"vendor/lineage", "device/lineage/sepolicy"} & paths
    assert {"device/oneplus/infiniti", "vendor/oneplus/sm8850-common", "hardware/oplus"} <= paths


def test_release_file_is_used():
    assert (v.TAG, len(v.TAG_COMMIT)) == ("2026121600", 40)


@pytest.mark.parametrize("bad", [project(revision="17e40e73"), project(revision=None), project(revision="main"),
                                 project(upstream=None), project(path="../x"), project(path="/x"), project(path="a/.git/b")])
def test_bad_pins_are_reported(bad):
    assert v.pin_errors([bad])


@pytest.mark.parametrize("mine,theirs", [("a/b", "a/b"), ("a/b/c", "a/b"), ("a", "a/b")])
def test_path_clashes(mine, theirs):
    assert v.clashes([project(mine)], [], [project(theirs)], [])


def test_similar_names_are_not_clashes():
    assert v.clashes([project("a/bc")], [], [project("a/b")], []) == []


def test_repeated_paths_and_links():
    assert v.clashes([project(), project()], [], [], [])
    assert v.clashes([project()], ["x/y"], [], ["x/y"])
    assert v.clashes([project()], ["a/b/link"], [], [])
    assert v.clashes([project()], ["../out"], [], [])


def test_changed_signer_file_is_refused():
    with pytest.raises(v.VerifyError):
        v.check_signers({"https://example.org": b"contact@grapheneos.org ssh-ed25519 AAAA"})


@pytest.mark.parametrize("status,ok", [("ahead", True), ("identical", True), ("behind", False), ("diverged", False)])
def test_commit_must_be_on_its_branch(status, ok):
    assert (v.commit_error(project(), lambda *a: json.dumps({"status": status})) is None) is ok


def test_missing_commit_is_reported():
    def fetch(url, headers):
        raise urllib.error.HTTPError(url, 404, "x", {}, None)
    assert "404" in v.commit_error(project(), fetch)


@pytest.fixture
def signed(tmp_path):
    """A repository with a good tag, a tag by someone else and an unsigned tag."""
    for name in ("good", "other"):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", tmp_path / name], check=True)
    repo = tmp_path / "repo"

    def git(*args):
        base = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "gpg.format=ssh"]
        return subprocess.run([*base, *args], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "init", "-q", repo], check=True)
    git("commit", "-q", "--no-gpg-sign", "--allow-empty", "-m", "x")
    git("-c", f"user.signingkey={tmp_path / 'good'}", "tag", "-s", "-m", "x", "good")
    git("-c", f"user.signingkey={tmp_path / 'other'}", "tag", "-s", "-m", "x", "other")
    git("tag", "--no-sign", "-a", "-m", "x", "unsigned")
    signers = f"{v.SIGNER} {(tmp_path / 'good.pub').read_text()}".encode()
    return str(repo), signers, git("rev-parse", "HEAD")


def test_tag_signature(signed):
    repo, signers, commit = signed
    v.check_tag(repo, signers, "good", commit)
    for tag in ("other", "unsigned", "absent"):
        with pytest.raises(v.VerifyError, match="bad signature"):
            v.check_tag(repo, signers, tag, commit)
    with pytest.raises(v.VerifyError, match="points to"):
        v.check_tag(repo, signers, "good", "0" * 40)
