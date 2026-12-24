"""Write names-only baselines of stock drivers. No driver code or data is copied.

Usage: baseline.py OUT_DIR vendor_boot=DIR vendor_dlkm=DIR system_dlkm=DIR
Each DIR is that image's extracted lib/modules folder.
"""
import collections
import pathlib
import re
import struct
import sys


def read_module(data):
    """Return (imported names, exported names, vermagic) from an arm64 .ko."""
    if data[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<H", data, 18)[0] != 183:
        raise ValueError("not a little-endian arm64 ELF file")
    offset, = struct.unpack_from("<Q", data, 40)
    size, count, names_index = struct.unpack_from("<3H", data, 58)
    headers = [struct.unpack_from("<2I4Q2I2Q", data, offset + i * size) for i in range(count)]

    def body(h):
        return data[h[4]:h[4] + h[5]]

    def text(table, start):
        return table[start:table.index(b"\0", start)].decode()

    names = body(headers[names_index])
    sections = {text(names, h[0]): h for h in headers}
    symtab = sections[".symtab"]
    strings = body(headers[symtab[6]])
    imports, exports = set(), set()
    for name, info, _, section, _, _ in struct.iter_unpack("<I2BH2Q", body(symtab)):
        symbol = text(strings, name)
        if section == 0 and info >> 4 and symbol:
            imports.add(symbol)
        elif section and symbol.startswith("__ksymtab_"):
            exports.add(symbol.removeprefix("__ksymtab_"))
    info = dict(e.split(b"=", 1) for e in body(sections[".modinfo"]).split(b"\0") if b"=" in e)
    return imports, exports, info[b"vermagic"].decode().strip()


def base(path):
    return path.strip().rsplit("/", 1)[-1]


def dependencies(text):
    rows = (line.split(":", 1) for line in text.splitlines() if line)
    return sorted(" ".join([base(name) + ":", *map(base, deps.split())]).rstrip() for name, deps in rows)


def write(path, lines):
    path.write_text("".join(f"{line}\n" for line in lines))


def main():
    out = pathlib.Path(sys.argv[1])
    folders = {name: pathlib.Path(path) for name, path in (a.split("=", 1) for a in sys.argv[2:])}
    if set(folders) != {"vendor_boot", "vendor_dlkm", "system_dlkm"}:
        sys.exit(__doc__)
    out.mkdir(parents=True, exist_ok=True)
    imports, exports, versions = set(), set(), collections.Counter()
    for part, folder in folders.items():
        for load in sorted(folder.rglob("modules.load*")):
            write(out / f"{part}.{load.name}", [base(l) for l in load.read_text().splitlines() if l.strip()])
        write(out / f"{part}.modules.dep", dependencies(next(folder.rglob("modules.dep")).read_text()))
        for path in sorted(folder.rglob("*.ko")):
            wanted, offered, vermagic = read_module(path.read_bytes())
            versions[part, vermagic] += 1
            # Google's own drivers are built with the core kernel. A vendor driver of the same name is not.
            if part != "system_dlkm":
                imports |= wanted
                exports |= offered
    needed = sorted(imports - exports)
    if not all(re.fullmatch(r"[\w.$]+", s) for s in needed):
        sys.exit("unexpected symbol name")
    write(out / "core_symbols_needed.txt", needed)
    write(out / "vermagic.txt", [f"{part} {n} {v}" for (part, v), n in sorted(versions.items())])


if __name__ == "__main__":
    main()
