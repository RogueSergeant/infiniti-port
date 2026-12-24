"""Check images.zip, which install day flashes from: every image must be one we checked, with nothing extra.

check_images.py images.zip TARGET_FILES_DIR
"""
import hashlib
import json
import pathlib
import sys
import zipfile

OURS = set(json.loads((pathlib.Path(__file__).resolve().parent / "stock_baseline.json").read_text())["our_partitions"])
# super_empty.img only describes an empty system area. The text files tell fastboot what to do.
OTHERS = {"super_empty.img": "IMAGES/super_empty.img", "android-info.txt": "OTA/android-info.txt", "fastboot-info.txt": "META/fastboot-info.txt"}


def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def check(package, top):
    """Returns (problems, {file name: sha256})."""
    top, problems, found = pathlib.Path(top), [], {}
    wanted = {**{f"{n}.img": f"IMAGES/{n}.img" for n in OURS}, **OTHERS}
    try:
        with zipfile.ZipFile(package) as z:
            names = z.namelist()
            if len(set(names)) != len(names):
                problems.append("images.zip has duplicate entries")
            for name in sorted(set(names)):
                if name not in wanted:
                    problems.append(f"images.zip: unexpected file {name}")
                    continue
                with z.open(name) as f:
                    found[name] = digest(f)
                source = top / wanted[name]
                if not source.is_file():
                    problems.append(f"images.zip: {name} is not in the checked files")
                    continue
                with source.open("rb") as f:
                    if digest(f) != found[name]:
                        problems.append(f"images.zip: {name} differs from the checked one")
    except (OSError, zipfile.BadZipFile) as error:
        return [*problems, f"images.zip cannot be read: {error}"], found
    problems += [f"images.zip: {n}.img is missing" for n in sorted(OURS) if f"{n}.img" not in found]
    return problems, found


if __name__ == "__main__":
    found = check(*sys.argv[1:3])[0]
    if found:
        sys.exit("\n".join(found))
    print("images.zip OK")
