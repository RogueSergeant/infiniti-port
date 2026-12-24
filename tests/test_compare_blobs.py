import hashlib
import json
import shutil
import subprocess
import zipfile

import pytest

import release_files as rf
import compare_blobs as cb
import elf64

SCRIPT = '''
from extract_utils.fixups_blob import blob_fixup, blob_fixups_user_type
from extract_utils.fixups_lib import lib_fixups, lib_fixups_user_type
from extract_utils.main import ExtractUtils, ExtractUtilsModule
blob_fixups: blob_fixups_user_type = {
    'vendor/etc/a.conf': blob_fixup().regex_replace('DEBUG=1', 'DEBUG=0'),
    ('vendor/lib64/x.so', 'vendor/lib64/y.so'): blob_fixup().replace_needed('old.so', 'longer-new.so'),
}
module = ExtractUtilsModule('phone', 'maker', blob_fixups=blob_fixups)
if __name__ == '__main__':
    raise SystemExit('must not run')
'''


def test_reads_lists():
    text = "# note\n\nvendor/a\n-vendor/b.apk;PRESIGNED|0123\nodm/c:vendor/d;TRYSRCFIRST;SYMLINK=e\n"
    entries = cb.parse_list(text)
    assert [(e["src"], e["dst"]) for e in entries] == [("vendor/a", "vendor/a"), ("vendor/b.apk", "vendor/b.apk"), ("odm/c", "vendor/d")]
    assert cb.candidates(entries[2]) == ["odm/c", "vendor/d"]
    assert cb.candidates({**entries[2], "options": []}) == ["vendor/d", "odm/c"]


def test_reads_documented_fixups(tmp_path):
    (tmp_path / "extract-files.py").write_text(SCRIPT)
    fixups = cb.load_fixups(tmp_path / "extract-files.py")
    assert fixups["vendor/etc/a.conf"] == [("regex_replace", ("DEBUG=1", "DEBUG=0"))]
    assert fixups["vendor/lib64/x.so"] == fixups["vendor/lib64/y.so"]


@pytest.mark.parametrize("data,step,result", [
    (b"DEBUG=1\n", ("regex_replace", ("=1", "=0")), b"DEBUG=0\n"),
    (b"\xffab", ("binary_regex_replace", (b"\xffa", b"\xfea")), b"\xfeab"),
    (b"lib_long.so\0", ("replace_needed", ("lib_long.so", "lib.so")), b"lib.so\0\0\0\0\0\0"),
    (b"a\n", ("add_line_if_missing", ("b",)), b"a\nb\n"), (b"a", ("add_line_if_missing", ("b",)), b"a\nb"),
    (b"a\nb\n", ("add_line_if_missing", ("b",)), b"a\nb\n"),
])
def test_exact_fixups(data, step, result):
    assert cb.apply_fixups(data, [step]) == (result, [])


def test_fixups_that_need_tools_are_left():
    step = ("replace_needed", ("a.so", "longer.so"))
    assert cb.apply_fixups(b"x", [step]) == (b"x", [step])


def make_library(code, libraries):
    strings, dynamic = b"\0", b""
    for name in libraries:
        dynamic += elf64.struct.pack("<QQ", elf64.DT_NEEDED, len(strings))
        strings += name.encode() + b"\0"
    contents = [("", 0, b"", 0), (".text", 1, code, 0), (".dynamic", 6, dynamic, 3), (".dynstr", 3, strings, 0)]
    names = b"\0.text\0.dynamic\0.dynstr\0.shstrtab\0"
    contents.append((".shstrtab", 3, names, 0))
    body = headers = b""
    for label, kind, data, link in contents:
        headers += rf.section_header(names.index(label.encode() + b"\0") if label else 0, kind, 64 + len(body), len(data), link)
        body += data
    return elf64.struct.pack("<16sHHIQQQIHHHHHH", b"\x7fELF\x02\x01\x01", 3, 183, 1, 0, 0, 64 + len(body), 0, 64, 0, 0, 64, 5, 4) + body + headers


def classify(ours, theirs, steps=()):
    sha = cb.blob_sha1(theirs)
    return cb.classify({}, list(steps), ours, (sha, len(theirs)), lambda _: theirs)


def test_git_hash_matches_git(tmp_path):
    (tmp_path / "f").write_bytes(b"hello")
    assert cb.blob_sha1(b"hello") == rf.run("git", "hash-object", tmp_path / "f").decode().strip()


def test_classification():
    fix = ("replace_needed", ("old.so", "longer-new.so"))
    assert classify(b"a", b"a")[0] == "same"
    assert classify(b"", b"")[0] == "same"
    assert classify(b"a", b"b")[0] == "different"
    assert classify(b"x=1", b"x=0", [("regex_replace", ("1", "0"))])[0] == "same after documented fix-up"
    assert classify(b"x=1", b"x=2", [("regex_replace", ("1", "0"))])[0] == "different"
    assert classify(b"a", b"a", [("regex_replace", ("1", "0"))])[0] == "fix-up had no effect"
    assert cb.classify({}, [], None, ("x", 1), None)[0] == "missing"
    assert cb.classify({}, [], b"a", None, None)[0] == "unpublished"
    before = make_library(b"code" * 4, ["old.so", "libc.so"])
    assert classify(before, make_library(b"code" * 4, ["longer-new.so", "libc.so"]), [fix])[0] == "only linking changed by fix-up"
    status, detail = classify(before, make_library(b"codecodeevilcode", ["longer-new.so", "libc.so"]), [fix])
    assert status == "different" and ".text (1 instructions)" in detail
    assert "libraries differ" in classify(before, make_library(b"code" * 4, ["evil.so", "libc.so"]), [fix])[1]


def test_large_files_use_their_sha256():
    data = b"big" * 1000
    pointer = b"version https://git-lfs.github.com/spec/v1\noid sha256:%s\nsize 3000\n"
    assert classify(data, pointer % hashlib.sha256(data).hexdigest().encode())[0] == "same"
    assert classify(data, pointer % hashlib.sha256(b"other").hexdigest().encode())[0] == "different"


@pytest.mark.skipif(not shutil.which("mkfs.erofs"), reason="needs erofs-utils")
def test_whole_comparison(tmp_path):
    files = tmp_path / "vendor"
    (files / "etc").mkdir(parents=True)
    (files / "etc/a.conf").write_text("DEBUG=1\n")
    (files / "etc/link.conf").symlink_to("a.conf")
    (files / "etc/b.conf").write_text("ours\n")
    images, work = tmp_path / "images", tmp_path / "work"
    images.mkdir()
    work.mkdir()
    rf.run("mkfs.erofs", images / "vendor.img", files)
    (tmp_path / "extract-files.py").write_text(SCRIPT)
    (tmp_path / "list.txt").write_text("vendor/etc/a.conf\nvendor/etc/link.conf\nvendor/etc/b.conf:vendor/etc/c.conf\nvendor/etc/gone\n")
    published = {"a.conf": b"DEBUG=0\n", "link.conf": b"DEBUG=1\n", "c.conf": b"ours\n", "gone": b"", "extra": b"x"}
    tree = {"truncated": False, "tree": [{"type": "blob", "path": f"proprietary/vendor/etc/{n}", "sha": cb.blob_sha1(d), "size": len(d)}
                                         for n, d in published.items()]}
    (tmp_path / "tree.json").write_text(json.dumps(tree))
    (tmp_path / "spec.json").write_text(json.dumps({"images": str(images), "published": [["r", "c", str(tmp_path / "tree.json")]],
                                                    "lists": [[str(tmp_path / "list.txt"), str(tmp_path / "extract-files.py")]]}))
    rf.run(rf.sys.executable, "-I", rf.ROOT / "scripts/compare_blobs.py", tmp_path / "spec.json", tmp_path / "out", work)
    result = json.loads((tmp_path / "out/comparison.json").read_text())
    assert {r["file"].rsplit("/")[-1]: r["status"] for r in result["files"]} == {
        "a.conf": "same after documented fix-up", "link.conf": "same", "c.conf": "same", "gone": "missing"}
    assert result["published_but_not_listed"] == ["vendor/etc/extra"]
    assert list(work.iterdir()) == []
