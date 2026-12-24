#!/usr/bin/env python3
"""Check the pinned sources before syncing.

  verify.py paths GRAPHENEOS_MANIFEST_DIR   well-formed pins, no path clashes (offline)
  verify.py tag GRAPHENEOS_MANIFEST_DIR     signature on the release tag, key checked at three official places
  verify.py commits                         every pin exists on its named upstream branch

GRAPHENEOS_MANIFEST_DIR is a clone of https://github.com/GrapheneOS/platform_manifest holding the tag.
Set GITHUB_TOKEN to raise the API rate limit.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

HERE = os.path.dirname(os.path.abspath(__file__))
LOCAL = os.path.join(HERE, "infiniti.xml")
with open(os.path.join(HERE, "graphene.env"), encoding="utf-8") as env:
    RELEASE = dict(line.strip().split("=", 1) for line in env if "=" in line)
TAG = RELEASE["GRAPHENE_TAG"]
TAG_COMMIT = RELEASE["GRAPHENE_MANIFEST_COMMIT"]
SIGNER = "contact@grapheneos.org"
SIGNERS_SHA256 = "e961fb1f44a4c069ca44d311a98ebecf2dc7fee39d5485629b8d66ec8bec98b3"
SIGNERS_URLS = (
    "https://grapheneos.org/allowed_signers",
    "https://releases.grapheneos.org/allowed_signers",
    "https://raw.githubusercontent.com/GrapheneOS/grapheneos.org/main/static/allowed_signers",
)


class VerifyError(Exception):
    pass


def parse(text):
    projects, dests = [], []
    for node in ET.fromstring(text).iter("project"):
        path = node.get("path") or node.get("name")
        projects.append({"path": path, "name": node.get("name"),
                         "revision": node.get("revision"), "upstream": node.get("upstream")})
        dests += [link.get("dest") for link in node if link.tag in ("linkfile", "copyfile")]
    return projects, dests


def unsafe(path):
    parts = PurePosixPath(path).parts
    return not parts or path.startswith("/") or ".." in parts or ".git" in parts or ".repo" in parts


def pin_errors(projects):
    errors = []
    for p in projects:
        if not re.fullmatch(r"[0-9a-f]{40}", p["revision"] or ""):
            errors.append(f"{p['path']}: revision is not a full commit")
        if not (p["upstream"] or "").startswith("refs/heads/"):
            errors.append(f"{p['path']}: no upstream branch")
        if unsafe(p["path"]):
            errors.append(f"{p['path']}: unsafe path")
    return errors


def clashes(local, local_dests, base, base_dests):
    errors = []
    mine = [p["path"] for p in local]
    theirs = {p["path"] for p in base}
    errors += [f"{p}: listed twice" for p in sorted({p for p in mine if mine.count(p) > 1})]
    for path in mine:
        if path in theirs:
            errors.append(f"{path}: already in the GrapheneOS manifest")
        parents = {str(x) for x in PurePosixPath(path).parents}
        errors += [f"{path}: inside {x}" for x in sorted(parents & (theirs | set(mine)))]
        errors += [f"{path}: contains {x}" for x in sorted(theirs) if x.startswith(path + "/")]
    for dest in local_dests:
        if unsafe(dest):
            errors.append(f"{dest}: unsafe link target")
        if dest in base_dests or local_dests.count(dest) > 1:
            errors.append(f"{dest}: link target used twice")
        parents = {str(x) for x in PurePosixPath(dest).parents} | {dest}
        errors += [f"{dest}: link target inside {x}" for x in sorted(parents & (theirs | set(mine)))]
    return errors


def get(url, headers=None):
    request = urllib.request.Request(url, headers={"User-Agent": "infiniti-verify", **(headers or {})})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)


def check_signers(copies):
    for source, data in copies.items():
        if hashlib.sha256(data).hexdigest() != SIGNERS_SHA256:
            raise VerifyError(f"{source}: allowed_signers differs from the recorded key file")


def check_tag(repo, signers, tag=TAG, commit=TAG_COMMIT, signer=SIGNER):
    with tempfile.NamedTemporaryFile() as f:
        f.write(signers)
        f.flush()
        result = git(repo, "-c", "gpg.format=ssh", "-c", f"gpg.ssh.allowedSignersFile={f.name}",
                     "verify-tag", "--raw", f"refs/tags/{tag}")
    if result.returncode or f'Good "git" signature for {signer} ' not in result.stdout + result.stderr:
        raise VerifyError(f"tag {tag}: bad signature: {(result.stdout + result.stderr).strip()}")
    found = git(repo, "rev-parse", f"refs/tags/{tag}^{{commit}}").stdout.strip()
    if found != commit:
        raise VerifyError(f"tag {tag}: points to {found}, expected {commit}")


def commit_error(project, fetch=get):
    """A commit in any fork resolves through the parent repository, so ask whether it is on the branch."""
    branch = project["upstream"].removeprefix("refs/heads/")
    url = f"https://api.github.com/repos/{project['name']}/compare/{project['revision']}...{branch}"
    headers = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    try:
        status = json.loads(fetch(url, headers))["status"]
    except urllib.error.HTTPError as error:
        return f"{project['path']}: HTTP {error.code}"
    if status not in ("ahead", "identical"):
        return f"{project['path']}: commit is not on {branch} ({status})"
    return None


def base_manifest(repo):
    result = git(repo, "show", f"{TAG_COMMIT}:default.xml")
    if result.returncode:
        raise VerifyError(result.stderr.strip())
    return parse(result.stdout)


def main(argv):
    if argv[:1] not in (["paths"], ["tag"], ["commits"]) or len(argv) != (1 if argv[0] == "commits" else 2):
        print(__doc__, file=sys.stderr)
        return 2
    with open(LOCAL, encoding="utf-8") as f:
        local, dests = parse(f.read())
    errors = pin_errors(local)
    try:
        if argv[0] == "paths":
            errors += clashes(local, dests, *base_manifest(argv[1]))
        elif argv[0] == "tag":
            copies = {url: get(url) for url in SIGNERS_URLS}
            check_signers(copies)
            check_tag(argv[1], copies[SIGNERS_URLS[0]])
        elif not errors:
            with ThreadPoolExecutor(8) as pool:
                errors += [e for e in pool.map(commit_error, local) if e]
    except (VerifyError, urllib.error.URLError) as error:
        errors.append(str(error))
    for error in errors:
        print(error, file=sys.stderr)
    if not errors:
        print(f"{argv[0]}: ok ({len(local)} projects)")
    return bool(errors)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
