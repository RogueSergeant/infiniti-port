import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_public as cp

DENY = ["secretname"]


@pytest.mark.parametrize("path,data", [
    ("a.img", b"x"), ("a", b"\x7fELF.."), ("a", b"ANDROID!.."), ("a", b"AVB0.."),
    ("a", b"-----BEGIN " + cp.KEY_MARKER), ("a", b"hi SecretName"), ("secretname/a", b"x"),
    ("a", b"x" * (cp.MAX_SIZE + 1)),
])
def test_blocks_private_content(path, data):
    assert cp.problems(path, data, DENY)


def test_allows_normal_text():
    assert cp.problems("kernel/a.patch", b"diff --git a b", DENY) == []


@pytest.mark.parametrize("author,message", [
    ("Someone <a@b.c>", "ok"), (cp.AUTHOR, "x\n\n" + cp.ATTRIBUTION[0] + " Bot"), (cp.AUTHOR, "for secretname"),
])
def test_blocks_bad_commits(author, message):
    assert cp.commit_problems(author, author, message, DENY)


def run(repo, *args, **kw):
    return subprocess.run(args, cwd=repo, capture_output=True, text=True, **kw)


def test_full_check_catches_file_removed_later(tmp_path):
    repo, deny = tmp_path / "r", tmp_path / "deny.txt"
    repo.mkdir()
    deny.write_text("secretname\n")
    env = {**os.environ, "PORT_DENYLIST": str(deny)}
    name, email = cp.AUTHOR[:-1].split(" <")
    run(repo, "git", "init", "-q")
    run(repo, "git", "config", "user.name", name)
    run(repo, "git", "config", "user.email", email)
    check = [sys.executable, str(ROOT / "scripts/check_public.py")]

    def commit(message):
        run(repo, "git", "add", "-A")
        run(repo, "git", "commit", "-qm", message, check=True)

    (repo / "a").write_text("fine")
    commit("one")
    assert run(repo, *check, env=env).returncode == 0
    (repo / "b").write_text("secretname")
    commit("two")
    (repo / "b").unlink()
    commit("three")
    assert run(repo, *check, env=env).returncode != 0
    assert run(repo, *check, env={**env, "PORT_DENYLIST": ""}).returncode != 0
