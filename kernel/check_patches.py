"""Check every ported patch changes exactly the lines its GrapheneOS original does.

Usage: check_patches.py ORIGINALS_DIR
ORIGINALS_DIR holds FULL_COMMIT.patch files; missing ones are downloaded there.
"""
import json
import pathlib
import re
import sys
import urllib.request

HERE = pathlib.Path(__file__).parent
URL = json.loads((HERE / "sources.json").read_text())["patches"]["url"]
OWN = "Written for infiniti-port; not a GrapheneOS change."


def changes(patch):
    """Map each file to its removed and added lines, in order."""
    result = {}
    name = None
    left = right = 0
    for line in patch.splitlines():
        if left > 0 or right > 0:
            if line[:1] in "+-" and line:
                result[name].append(line)
            left -= line[:1] in ("-", " ", "")
            right -= line[:1] in ("+", " ", "")
        elif line.startswith("+++ b/"):
            name = line[6:]
            result[name] = []
        elif m := re.match(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", line):
            left, right = int(m[1] or 1), int(m[2] or 1)
    return result


def header(patch):
    return re.search(r"^From: .*$", patch, re.M)[0], re.search(r"^Date: .*$", patch, re.M)[0]


def source(patch):
    return re.findall(r"^\(cherry picked from GrapheneOS/kernel_common-6\.12 commit ([0-9a-f]{40})\)$", patch, re.M)


def problems(name, ours, original):
    found = []
    if header(ours) != header(original):
        found.append(f"{name}: author or date changed")
    if not changes(original) or changes(ours) != changes(original):
        found.append(f"{name}: changed lines differ from the original")
    return found


def main():
    folder = pathlib.Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    found, count = [], 0
    for path in sorted((HERE / "patches").glob("*/*.patch")):
        ours = path.read_text()
        commits = source(ours)
        if not commits and OWN in ours:
            continue
        if len(commits) != 1:
            found.append(f"{path.name}: needs one source commit")
            continue
        original = folder / f"{commits[0]}.patch"
        if not original.exists():
            with urllib.request.urlopen(f"{URL}/commit/{commits[0]}.patch") as response:
                original.write_bytes(response.read())
        found += problems(path.name, ours, original.read_text())
        count += 1
    if found:
        sys.exit("\n".join(found))
    print(f"{count} patches match their originals")


if __name__ == "__main__":
    main()
