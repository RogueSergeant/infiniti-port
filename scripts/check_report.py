"""Confirm that a release passed every check, and that the files here are the ones that were checked.

check_report.py REPORT.json SIGNED_DIR [UNPACKED_IMAGES_DIR]
"""
import json
import pathlib
import sys

import check_images

FILES = ("images.zip", "ota.zip", "target_files.zip")


def hashes(folder, names=FILES):
    found = {}
    for name in names:
        with (pathlib.Path(folder) / name).open("rb") as f:
            found[name] = check_images.digest(f)
    return found


def check(report, signed, unpacked=None):
    try:
        report = json.loads(pathlib.Path(report).read_text())
        if report["passed"] is not True or any(report["problems"].values()):
            return ["this release did not pass its checks"]
        wanted, images = report["files"], report["images"]
        if set(wanted) != set(FILES) or not images:
            return ["the report does not name the files it checked"]
        now = hashes(signed)
        problems = [f"{n}: not the file that was checked" for n in FILES if now[n] != wanted[n]]
        if unpacked:
            present = sorted(p.name for p in pathlib.Path(unpacked).iterdir() if p.suffix == ".img")
            problems += [f"{n}: not in the checked images.zip" for n in present if n not in images]
            present = [n for n in present if n in images]
            now = hashes(unpacked, present)
            problems += [f"{n}: not the image that was checked" for n in present if now[n] != images[n]]
            problems += [f"{n}: missing from the unpacked images" for n in images if n.endswith(".img") and n not in present]
        return problems
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return [f"cannot confirm this release: {error!r}"]


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    found = check(*sys.argv[1:])
    if found:
        sys.exit("\n".join(["Do not install.", *found]))
    report = json.loads(pathlib.Path(sys.argv[1]).read_text())
    kind = report["build"] + {True: ", with the ad list", False: ", without the ad list"}.get(report.get("ad_list"), "")
    print(f"Every check passed, and these are the files that were checked. Build: {kind}")
