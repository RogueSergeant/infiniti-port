"""Fetch the pinned sources the core kernel build needs, by exact commit."""
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).parent


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def fetch(project, root):
    repo = root / project["path"]
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q")
    options = ["--depth=1"]
    if "sparse" in project:
        options.append("--filter=blob:none")
        git(repo, "sparse-checkout", "set", *project["sparse"])
        git(repo, "config", "remote.origin.promisor", "true")
        git(repo, "config", "remote.origin.partialclonefilter", "blob:none")
    git(repo, "config", "remote.origin.url", project["url"])
    git(repo, "fetch", "-q", *options, "origin", project["commit"])
    git(repo, "checkout", "-q", "--detach", project["commit"])
    head = git(repo, "rev-parse", "HEAD")
    if head != project["commit"]:
        raise SystemExit(f"{project['path']}: got {head}, wanted {project['commit']}")
    print(project["path"], head, flush=True)


def main():
    root = pathlib.Path(sys.argv[1])
    for project in json.loads((HERE / "sources.json").read_text())["projects"]:
        if project.get("ci"):
            fetch(project, root)


if __name__ == "__main__":
    main()
