"""Check images.zip, which install day flashes from: every image must be one we checked, with nothing extra.

check_images.py images.zip TARGET_FILES_DIR
"""
import hashlib
import json
import os
import pathlib
import stat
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


def check_unpacked(package, top):
    """The other checks read the unpacked files, so those must be exactly what target_files.zip holds."""
    top, problems = pathlib.Path(top), []
    present = {str(p.relative_to(top)) for p in top.rglob("*") if p.is_symlink() or p.is_file()}
    try:
        with zipfile.ZipFile(package) as z:
            items = [i for i in z.infolist() if not i.is_dir()]
            names = [i.filename for i in items]
            if len(set(names)) != len(names):
                problems.append("target_files.zip has duplicate entries")
            problems += [f"{n} is not in target_files.zip" for n in sorted(present - set(names))]
            for item in items:
                path = top / item.filename
                if item.filename not in present:
                    problems.append(f"{item.filename} is not in the unpacked files")
                elif stat.S_ISLNK(item.external_attr >> 16) or path.is_symlink():
                    if not path.is_symlink() or z.read(item).decode() != os.readlink(path):
                        problems.append(f"{item.filename} differs from the one in target_files.zip")
                else:
                    with z.open(item) as one, path.open("rb") as other:
                        if digest(one) != digest(other):
                            problems.append(f"{item.filename} differs from the one in target_files.zip")
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        problems.append(f"target_files.zip cannot be read: {error}")
    return problems


if __name__ == "__main__":
    found = check(*sys.argv[1:3])[0]
    if found:
        sys.exit("\n".join(found))
    print("images.zip OK")
