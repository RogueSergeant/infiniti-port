import os
import re
import subprocess

import pytest

import release_files as rf

GOOD = {"uname": 'case "$1" in -s) echo Linux;; -m) echo x86_64;; *) echo Linux x86_64;; esac', "nproc": "echo 16",
        "df": 'echo header; echo "/dev/x 900000000 1 500000000 1% /"', "findmnt": "echo '/dev/nvme0n1p3[/home] btrfs'",
        "lsblk": '[ "$3" = /dev/nvme0n1p3 ] && echo "   0"', "curl": "exit 0", "podman": "exit 0", "distrobox": "exit 0", "unshare": "exit 0",
        "ls": 'case "$1" in *check_host*) printf "a\\nA\\n";; *) /bin/ls "$@";; esac'}


@pytest.fixture
def host(tmp_path):
    """Run check_host.sh against made-up commands."""
    (tmp_path / "work").mkdir()
    (tmp_path / "kvm").touch()
    (tmp_path / "in_container").touch()

    def check(memory=32500000, swap=8388608, container=True, work="work", kvm="kvm", args=(), **changes):
        tools = tmp_path / "bin"
        tools.mkdir(exist_ok=True)
        for name, body in {**GOOD, **changes}.items():
            (tools / name).write_text(f"#!/bin/sh\n{body}\n")
            (tools / name).chmod(0o755)
        (tmp_path / "meminfo").write_text(f"MemTotal:       {memory} kB\nMemFree: 1 kB\nSwapTotal:      {swap} kB\n")
        env = {"PATH": f"{tools}:/usr/bin:/bin", "MEMINFO": str(tmp_path / "meminfo"), "KVM_DEVICE": str(tmp_path / kvm),
               "CONTAINER_MARK": str(tmp_path / ("in_container" if container else "none"))}
        return subprocess.run(["bash", rf.ROOT / "scripts/check_host.sh", tmp_path / work, *args], env=env, capture_output=True, text=True)
    return check


@pytest.mark.parametrize("container", [True, False])
def test_good_pc(host, tmp_path, container):
    result = host(container=container)
    assert result.returncode == 0 and "FAIL" not in result.stdout, result.stdout
    assert list((tmp_path / "work").iterdir()) == []


@pytest.mark.parametrize("change,text", [
    ({"uname": 'case "$1" in -s) echo Linux;; *) echo aarch64;; esac'}, "needs 64-bit"), ({"nproc": "echo 6"}, "6 processor threads"),
    ({"memory": 16000000}, "GiB memory, needs"), ({"df": 'echo h; echo "/dev/x 1 1 300000000 1% /"'}, "307 GB free"),
    ({"findmnt": "echo '/dev/sda1 ntfs3'"}, "drive type is ntfs3"), ({"lsblk": "echo 1"}, "spinning"), ({"curl": "exit 6"}, "cannot reach"),
    ({"ls": "echo a"}, "not case-sensitive"), ({"kvm": "nothing"}, "no access to"), ({"work": "missing"}, "does not exist"),
])
def test_unsuitable_pc(host, change, text):
    result = host(**change)
    assert result.returncode == 1
    assert any(line.startswith("FAIL") and text in line for line in result.stdout.splitlines()), result.stdout


def test_more_space_can_be_asked_for(host):
    big = 'echo h; echo "/dev/x 1 1 800000000 1% /"'
    assert host(df=big, args=["800"]).returncode == 0
    result = host(args=["800"])
    assert result.returncode == 1 and "needs 800 GB" in result.stdout


def test_memory_below_64_gb_warns(host):
    result = host()
    assert result.returncode == 0 and "this PC has 30 GiB plus 8 GiB of swap" in result.stdout
    assert "Android 17 may need" not in host(memory=65000000).stdout


def test_unknown_drive_only_warns(host):
    result = host(lsblk="exit 1")
    assert result.returncode == 0 and "WARN  could not tell" in result.stdout


def setup(tmp_path, *args, exists=False, container=False):
    tools, log = tmp_path / "bin", tmp_path / "log"
    tools.mkdir()
    for name in ("podman", "distrobox", "sudo", "rpm-ostree"):
        (tools / name).write_text(f'#!/bin/sh\necho {name} "$@" >> {log}\n[ "$1 $2" != "container exists" ] || exit {0 if exists else 1}\n')
        (tools / name).chmod(0o755)
    (tmp_path / "work").mkdir()
    env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "CONTAINER_MARK": str(tools if container else tmp_path / "none")}
    result = subprocess.run(["bash", rf.ROOT / "scripts/setup_container.sh", *args], cwd=tmp_path, env=env, capture_output=True, text=True)
    return result, log.read_text() if log.exists() else ""


def test_container_is_created_without_touching_the_host(tmp_path):
    result, log = setup(tmp_path, "work")
    assert result.returncode == 0, result.stderr
    assert "podman run --rm localhost/infiniti-build cat /etc/infiniti-packages.txt" in log
    assert (tmp_path / "work/container-packages.txt").exists()
    assert "podman build" in log and f"--home {(tmp_path / 'work').resolve()}/home" in log
    assert "sudo" not in log and "rpm-ostree" not in log and "--root" not in log


def test_existing_container_is_kept(tmp_path):
    result, log = setup(tmp_path, "work", exists=True)
    assert result.returncode == 0 and log == "podman container exists infiniti-build\n"


def test_not_from_inside_a_container(tmp_path):
    result, log = setup(tmp_path, "work", container=True)
    assert result.returncode and log == ""


def test_removal(tmp_path):
    result, log = setup(tmp_path, "--remove")
    assert result.returncode == 0 and "distrobox rm" in log and "podman rmi" in log


def test_container_starts_from_one_exact_image():
    text = (rf.ROOT / "scripts/Containerfile").read_text()
    assert re.search(r"^FROM docker.io/library/ubuntu@sha256:[0-9a-f]{64}$", text, re.M) and text.count("FROM ") == 1


def test_container_packages_come_from_one_fixed_day():
    text = (rf.ROOT / "scripts/Containerfile").read_text()
    assert re.search(r"URIs: https://snapshot.ubuntu.com/ubuntu/20\d{6}T\d{6}Z\|", text)
    # Signatures on the packages must always be checked.
    assert not re.search(r"allow-unauthenticated|allow-insecure|trusted=yes|AllowUnauthenticated", text, re.I)


def test_guides_never_put_the_keys_in_the_container_home():
    for path in (rf.ROOT / "docs").glob("*.md"):
        assert not re.search(r"~/\S*keys", path.read_text()), path
