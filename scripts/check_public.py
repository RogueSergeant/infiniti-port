"""Refuse to publish private files, large binaries, keys or personal details."""
import os
import subprocess
import sys

MAX_SIZE = 4 * 1024 * 1024
BAD_SUFFIXES = (".img", ".ko", ".elf", ".apk", ".apex", ".jar", ".zip", ".pem", ".pk8", ".p12", ".jks", ".key", ".so", ".bin", ".avbpubkey")
BAD_MAGIC = {b"\x7fELF": "ELF binary", b"ANDROID!": "boot image", b"AVB0": "AVB image", b"PK\x03\x04": "zip archive", b"CrAU": "OTA payload"}
KEY_MARKER = b"PRIVATE " + b"KEY-----"
AUTHOR = "RogueSergeant <128942394+RogueSergeant@users.noreply.github.com>"
ATTRIBUTION = ("co-authored" + "-by:", "generated with " + "[claude", "claude" + "-session:")


def problems(path, data, denylist):
    found = []
    if path.lower().endswith(BAD_SUFFIXES):
        found.append("blocked file type")
    if len(data) > MAX_SIZE:
        found.append("larger than 4 MiB")
    found += [name for magic, name in BAD_MAGIC.items() if data.startswith(magic)]
    if KEY_MARKER in data:
        found.append("private key")
    text = (path.encode() + b"\n" + data).lower()
    if any(word.lower().encode() in text for word in denylist):
        found.append("personal detail")
    return found


def commit_problems(author, committer, message, denylist):
    found = []
    if author != AUTHOR or committer != AUTHOR:
        found.append("wrong author or committer")
    lower = message.lower()
    if any(word in lower for word in ATTRIBUTION):
        found.append("attribution line")
    if any(word.lower() in lower for word in denylist):
        found.append("personal detail in message")
    return found


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def check_commit(commit, denylist):
    fields = git("show", "-s", "--format=%an <%ae>%x00%cn <%ce>%x00%B", commit).decode().split("\0", 2)
    bad = [f"{commit[:12]}: {p}" for p in commit_problems(*fields, denylist)]
    names = git("diff-tree", "--root", "--no-commit-id", "-r", "-m", "--name-only", "--diff-filter=d", "-z", commit)
    for name in sorted({n for n in names.decode().split("\0") if n}):
        bad += [f"{commit[:12]} {name}: {p}" for p in problems(name, git("show", f"{commit}:{name}"), denylist)]
    return bad


def main():
    path = os.environ.get("PORT_DENYLIST")
    if not path or not os.path.isfile(path):
        sys.exit("PORT_DENYLIST must point to the private word list")
    with open(path) as f:
        denylist = [line.strip() for line in f if line.strip()]
    if not denylist:
        sys.exit("The private word list is empty")
    commits = git("rev-list", *(sys.argv[1:] or ["HEAD"])).decode().split()
    bad = [p for commit in commits for p in check_commit(commit, denylist)]
    if bad:
        sys.exit("\n".join(bad))
    print(f"{len(commits)} commits safe to publish")


if __name__ == "__main__":
    main()
