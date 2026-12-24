"""Record what a Kleaf dist folder holds, as text only. Never copies drivers or images.

Usage: record.py DIST RECORD
Every part is written even if another part fails. Failures go to errors.txt.
"""
import hashlib
import pathlib
import shutil
import struct
import sys
import tarfile

import baseline
import collect

EXPECTED = pathlib.Path(__file__).parent / "dist_files.txt"
COPIED = ("modules.load*", "*.modules.load", "*.modules.blocklist", "modules.dep", "vmlinux.symvers")


def files(dist, out, modules):
    rows = []
    for path in sorted(p for p in dist.rglob("*") if p.is_file()):
        with path.open("rb") as file:
            rows.append(f"{path.stat().st_size} {hashlib.file_digest(file, 'sha256').hexdigest()} {path.relative_to(dist)}")
    baseline.write(out / "files.txt", rows)


def differences(dist, out, modules):
    """List files LineageOS's rules promise but are absent (-), and files they do not mention (+)."""
    expected = set(EXPECTED.read_text().split())
    found = {p.name for p in dist.iterdir() if p.is_file()} - {"vmlinux.symvers"}
    baseline.write(out / "differences.txt", [f"-{n}" for n in sorted(expected - found)] + [f"+{n}" for n in sorted(found - expected)])


def lists(dist, out, modules):
    for pattern in COPIED:
        for path in dist.glob(pattern):
            shutil.copyfile(path, out / path.name)


def headers(dist, out, modules):
    archive, = dist.glob("*_kernel-uapi-headers.tar.gz")
    with tarfile.open(archive) as tar:
        baseline.write(out / "headers.txt", sorted(m.name for m in tar if m.isfile()))


def versions(dist, out, modules):
    baseline.write(out / "vermagic.txt", [f"{name} {baseline.read_module(data)[2]}" for name, data in modules.items()])


def imports(dist, out, modules):
    """List the checksum each driver expects for each symbol it uses."""
    rows = []
    for name, data in modules.items():
        body = collect.section(data, "__versions")
        for checksum, symbol in struct.iter_unpack("<Q56s", body):
            rows.append(f"{name} 0x{checksum:08x} {symbol.split(bytes(1))[0].decode()}")
    baseline.write(out / "imports.txt", rows)


def symbols(dist, out, modules):
    lines, problems = collect.merge_symbols(dist, {n: d for n, d in modules.items() if n not in collect.LEFT_OUT})
    baseline.write(out / "Module.symvers", lines)
    if problems:
        raise ValueError("; ".join(problems))


def main():
    dist, out = map(pathlib.Path, sys.argv[1:])
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    modules = {p.name: p.read_bytes() for p in sorted(dist.glob("*.ko"))}
    errors = []
    for part in (files, differences, lists, headers, versions, imports, symbols):
        try:
            part(dist, out, modules)
        except Exception as error:
            errors.append(f"{part.__name__}: {error!r}")
    baseline.write(out / "errors.txt", errors)
    print(*errors, sep="\n", file=sys.stderr)


if __name__ == "__main__":
    main()
