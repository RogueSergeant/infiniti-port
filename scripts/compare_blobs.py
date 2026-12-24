"""Compare the files LineageOS lists for this phone with stock firmware and with TheMuppets' published copies.

compare_blobs.py SPEC.json OUT_DIR WORK_DIR   (run with python3 -I; reads images, never writes to them)

SPEC.json: {"images": DIR, "lists": [[list file, extract-files.py], ...],
            "published": [[GitHub repo, commit, saved recursive tree JSON], ...]}
"""
import collections
import concurrent.futures
import hashlib
import io
import json
import pathlib
import posixpath
import re
import subprocess
import sys
import tempfile
import types
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import elf64

# Sections patchelf rewrites when it changes library names or versions. Code and data must not change.
LINK_SECTIONS = {".dynamic", ".dynstr", ".dynsym", ".gnu.version", ".gnu.version_r", ".gnu.hash", ".hash",
                 ".shstrtab", ".interp", ".note.gnu.build-id", ".note.android.ident", ".gnu_debugdata", "", ".rela.dyn"}


def parse_list(content):
    entries = []
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        head, *options = line.lstrip("-").split("|")[0].split(";")
        src, _, dst = head.partition(":")
        entries.append({"src": src, "dst": dst or src, "options": options})
    return entries


class Recorder:
    """Stands in for LineageOS's blob_fixup: records what would be done instead of doing it."""
    def __init__(self):
        self.steps = []

    def __getattr__(self, name):
        def record(*args):
            self.steps.append((name, args))
            return self
        return record


def load_fixups(script):
    """Read the documented fix-ups from extract-files.py by running it against stand-in modules."""
    class Anything(types.ModuleType):
        def __getattr__(self, name):
            return {} if name in ("lib_fixups",) else (lambda *a, **k: Anything("stub"))

    fixups = Anything("fixups_blob")
    fixups.blob_fixup, fixups.blob_fixups_user_type = Recorder, dict
    library = Anything("fixups_lib")
    library.lib_fixups, library.lib_fixups_user_type = {}, dict
    stubs = {"extract_utils": Anything("extract_utils"), "extract_utils.fixups_blob": fixups,
             "extract_utils.fixups_lib": library, "extract_utils.main": Anything("main"),
             "extract_utils_oplus": Anything("oplus")}
    saved = {name: sys.modules.get(name) for name in stubs}
    sys.modules.update(stubs)
    try:
        scope = {"__name__": "extract_files"}
        exec(compile(pathlib.Path(script).read_text(), str(script), "exec"), scope)
    finally:
        for name, module in saved.items():
            sys.modules.pop(name)
            if module:
                sys.modules[name] = module
    result = {}
    for names, recorder in scope["blob_fixups"].items():
        for name in names if isinstance(names, tuple) else (names,):
            result.setdefault(name, []).extend(recorder.steps)
    return result


def apply_fixups(data, steps):
    """Apply every fix-up that can be reproduced exactly. Returns (data, steps that need a tool)."""
    left = []
    for name, args in steps:
        if name == "regex_replace":
            data = re.sub(args[0], args[1], data.decode()).encode()
        elif name == "binary_regex_replace":
            data = re.sub(args[0], args[1], data)
        elif name == "replace_needed" and len(args[0]) >= len(args[1]):
            data = re.sub(args[0].encode(), args[1].ljust(len(args[0]), "\0").encode(), data)
        elif name == "add_line_if_missing":
            if args[0] not in data.decode().splitlines():
                data += f"{args[0]}\n".encode() if data.endswith(b"\n") else f"\n{args[0]}".encode()
        else:
            left.append((name, args))
    return data, left


def expected_libraries(before, steps):
    libraries = list(before)
    for name, args in steps:
        if name == "replace_needed":
            libraries = [args[1] if lib == args[0] else lib for lib in libraries]
        elif name == "add_needed" and args[0] not in libraries:
            libraries.append(args[0])
    return sorted(libraries)


def compare_elf(ours, theirs, steps):
    """Check that only linking details changed, and changed as documented."""
    a, b = elf64.Elf(ours), elf64.Elf(theirs)
    before, after = a.sections(), b.sections()
    changed = sorted(n for n in before.keys() | after.keys() if before.get(n) != after.get(n) and n not in LINK_SECTIONS)
    libraries = sorted(b.dynamic(elf64.DT_NEEDED))
    wanted = expected_libraries(a.dynamic(elf64.DT_NEEDED), steps)
    notes = []
    if changed:
        notes.append("sections differ: " + ", ".join(f"{n} ({words_changed(before, after, n)})" for n in changed))
    if libraries != wanted:
        notes.append(f"libraries differ: {sorted(set(libraries) ^ set(wanted))}")
    if [s[0] for s in a.symbols(".dynsym")] != [s[0] for s in b.symbols(".dynsym")]:
        notes.append("dynamic symbols differ")
    return notes


def words_changed(before, after, name):
    a, b = b"".join(before.get(name, [])), b"".join(after.get(name, []))
    if len(a) != len(b):
        return "size changed"
    return f"{sum(a[i:i + 4] != b[i:i + 4] for i in range(0, len(a), 4))} instructions"


def compare_zip(ours, theirs):
    def entries(data):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return {i.filename: i.CRC for i in z.infolist()}
    a, b = entries(ours), entries(theirs)
    return sorted(n for n in a.keys() | b.keys() if a.get(n) != b.get(n))


def blob_sha1(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def image_path(path):
    """Map a dump path to (partition, path inside its image)."""
    partition, _, rest = path.partition("/")
    return partition, "/" + (path if partition == "system" else rest)


def read_file(images, path, work, depth=0):
    """Extract one file from its EROFS image, following links inside the partition. None if missing."""
    partition, inner = image_path(path)
    image = pathlib.Path(images) / f"{partition}.img"
    if not image.exists() or depth > 5:
        return None
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        target = pathlib.Path(tmp) / "file"
        result = subprocess.run(["fsck.erofs", f"--path={inner}", f"--extract={target}", str(image)],
                                capture_output=True, text=True)
        if target.is_symlink():
            link = posixpath.normpath(posixpath.join("/" + posixpath.dirname(path), str(target.readlink())))
            return read_file(images, link.lstrip("/"), work, depth + 1)
        if result.returncode or not target.is_file():
            if "failed to lookup" in result.stderr + result.stdout or "No such file" in result.stderr + result.stdout:
                return None
            raise RuntimeError(f"{path}: {result.stderr[-300:]}")
        return target.read_bytes()


def fetch(repo, sha):
    return subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github.raw", f"repos/{repo}/git/blobs/{sha}"],
                          check=True, capture_output=True).stdout


def lfs_sha256(pointer):
    match = re.search(rb"^oid sha256:([0-9a-f]{64})$", pointer, re.M)
    return match[1].decode() if pointer.startswith(b"version https://git-lfs") and match else None


def classify(entry, steps, data, published, get):
    """Return (status, detail). `get` downloads a published file only when its hash alone cannot settle it."""
    if data is None:
        return "missing", "not in our firmware"
    if published is None:
        return "unpublished", "TheMuppets do not have it"
    sha, size = published
    if blob_sha1(data) == sha:
        return ("fix-up had no effect", "") if steps else ("same", "")
    fixed, left = apply_fixups(data, steps)
    if not left and blob_sha1(fixed) == sha:
        return "same after documented fix-up", ", ".join(sorted({n for n, _ in steps}))
    theirs = get(sha)
    pointer = lfs_sha256(theirs) if size < 200 else None
    if pointer:
        ok = pointer == hashlib.sha256(fixed).hexdigest()
        return ("same" if ok else "different"), "large file, compared by SHA-256"
    if left:
        kinds = ", ".join(sorted({n for n, _ in left}))
        if fixed[:4] == b"\x7fELF" and theirs[:4] == b"\x7fELF":
            notes = compare_elf(fixed, theirs, left)
            return ("different" if notes else "only linking changed by fix-up"), "; ".join([kinds, *notes])
        if fixed[:2] == b"PK":
            return "app rebuilt by fix-up", f"{kinds}; changed entries: {compare_zip(fixed, theirs)}"
    return "different", f"our size {len(data)}, theirs {len(theirs)}"


def candidates(entry):
    paths = [entry["dst"], entry["src"]]
    return paths[::-1] if "TRYSRCFIRST" in entry["options"] else paths


def main(spec_file, out, work):
    spec = json.loads(pathlib.Path(spec_file).read_text())
    out, work = pathlib.Path(out), pathlib.Path(work)
    out.mkdir(parents=True, exist_ok=True)
    published = {}
    for repo, _, tree in spec["published"]:
        tree = json.loads(pathlib.Path(tree).read_text())
        if tree["truncated"]:
            sys.exit(f"{repo}: file list is truncated")
        published.update({t["path"].removeprefix("proprietary/"): (repo, t["sha"], t["size"])
                          for t in tree["tree"] if t["type"] == "blob" and t["path"].startswith("proprietary/")})
    entries = {}
    for list_file, script in spec["lists"]:
        fixups = load_fixups(script)
        for entry in parse_list(pathlib.Path(list_file).read_text()):
            steps = list(fixups.get(entry["dst"], []))
            if "FIX_SONAME" in entry["options"]:
                steps.insert(0, ("fix_soname", ()))
            entries[entry["dst"]] = (entry, steps)

    def check(item):
        entry, steps = item
        repo, *copy = published.get(entry["dst"], (None,))
        for source in dict.fromkeys(candidates(entry)):
            data = read_file(spec["images"], source, work)
            if data is not None:
                break
        status, detail = classify(entry, steps, data, copy or None, lambda sha: fetch(repo, sha))
        return {"file": entry["dst"], "source": source, "status": status, "detail": detail,
                "sha256": None if data is None else hashlib.sha256(data).hexdigest()}

    rows = []
    order = sorted(entries.values(), key=lambda e: e[0]["src"])
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for row in pool.map(check, order):
            rows.append(row)
    rows.sort(key=lambda r: (r["status"], r["file"]))
    extra = sorted(published.keys() - entries.keys())
    (out / "comparison.json").write_text(json.dumps({"files": rows, "published_but_not_listed": extra}, indent=1))
    for status, count in collections.Counter(r["status"] for r in rows).most_common():
        print(f"{count:5} {status}")
    print(f"{len(extra):5} published but not listed")


if __name__ == "__main__":
    main(*sys.argv[1:])
