"""Fetch pinned sources by exact commit.

Usage: fetch.py ROOT [MODE]
core      what the core kernel build needs (default)
full      every project
trimmed   every project, without unused compilers or Git data
common    only the kernel itself
lists     LineageOS's driver load lists
manifest  print the project list Kleaf reads; downloads nothing
check     confirm every pinned commit can still be downloaded
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).parent
# Kleaf reads the version string from these, so they keep their Git data.
KEEP_GIT = ("common", "vendor/")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def fetch(project, root, patterns=None, cone=True):
    repo = root / project["path"]
    commit = project["commit"]
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q")
    options = ["--depth=1"]
    if patterns:
        options.append("--filter=blob:none")
        git(repo, "sparse-checkout", "set", "--cone" if cone else "--no-cone", *patterns)
        git(repo, "config", "remote.origin.promisor", "true")
        git(repo, "config", "remote.origin.partialclonefilter", "blob:none")
    elif (repo / ".git/info/sparse-checkout").exists():
        git(repo, "sparse-checkout", "disable")
    git(repo, "config", "remote.origin.url", project["url"])
    shallow = repo / ".git/shallow"
    if not shallow.exists() or commit not in shallow.read_text().split():
        git(repo, "fetch", "-q", *options, "origin", commit)
    git(repo, "checkout", "-q", "--force", "--detach", commit)
    git(repo, "clean", "-ffdxq")
    head = git(repo, "rev-parse", "HEAD")
    if head != commit:
        raise SystemExit(f"{project['path']}: got {head}, wanted {commit}")
    print(project["path"], head, flush=True)


def link(project, root):
    for name, target in project.get("links", {}).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        path.symlink_to((root / project["path"] / target).relative_to(path.parent, walk_up=True))
        if not path.exists():
            raise SystemExit(f"{name}: link target is missing")


def available(pin):
    with tempfile.TemporaryDirectory() as folder:
        git(folder, "init", "-q")
        result = subprocess.run(["git", "-C", folder, "fetch", "-q", "--depth=1", "--filter=tree:0", pin["url"], pin["commit"]],
                                capture_output=True, text=True)
    return result.returncode == 0


def fetch_lists(pin, root):
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        git(folder, "init", "-q")
        git(folder, "fetch", "-q", "--depth=1", pin["url"], pin["commit"])
        for place, name in pin["files"].items():
            text = git(folder, "show", f"{pin['commit']}:{name}")
            (root / f"modules.load.{place}").write_text(text + "\n")


def fetch_all(projects, root, trimmed):
    for project in projects:
        fetch(project, root, project.get("trim") if trimmed else None, cone=False)
        if trimmed and not project["path"].startswith(KEEP_GIT):
            shutil.rmtree(root / project["path"] / ".git")
    for project in projects:
        link(project, root)


def main():
    root = pathlib.Path(sys.argv[1])
    mode = sys.argv[2] if len(sys.argv) > 2 else "core"
    sources = json.loads((HERE / "sources.json").read_text())
    projects = sources["projects"]
    if mode == "check":
        pins = [*projects, sources["load_lists"]]
        with ThreadPoolExecutor(4) as pool:
            missing = [p["url"] for p, ok in zip(pins, pool.map(available, pins)) if not ok]
        if missing:
            sys.exit("cannot download: " + " ".join(missing))
        print(f"{len(pins)} pinned commits can be downloaded")
    elif mode == "manifest":
        paths = [p["path"] for p in projects if (root / p["path"] / ".git").exists()]
        print("<manifest>", *(f'  <project path="{p}" />' for p in paths), "</manifest>", sep="\n")
    elif mode == "lists":
        fetch_lists(sources["load_lists"], root)
    elif mode == "common":
        fetch(next(p for p in projects if p["path"] == "common"), root)
    elif mode == "core":
        for project in projects:
            if project.get("ci"):
                fetch(project, root, project.get("sparse"))
    elif mode in ("full", "trimmed"):
        fetch_all(projects, root, mode == "trimmed")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
