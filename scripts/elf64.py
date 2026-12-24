"""Small reader for 64-bit little-endian ELF files: sections, symbols, linked libraries and module info."""
import struct

SHT_NOBITS = 8
DT_NEEDED, DT_SONAME = 1, 14
VERSION_NAME_SIZE = 56  # longer names (Rust) do not fit in __versions


class Elf:
    def __init__(self, data):
        if data[:6] != b"\x7fELF\x02\x01":
            raise ValueError("not a 64-bit little-endian ELF file")
        self.data = data
        offset, = struct.unpack_from("<Q", data, 40)
        size, count, names = struct.unpack_from("<HHH", data, 58)
        if offset + size * count > len(data):
            raise ValueError("truncated ELF file")
        raw = [struct.unpack_from("<IIQQQQIIQQ", data, offset + i * size) for i in range(count)]
        self.headers = [(h[0], h[1], h[4], h[5], h[6]) for h in raw]
        table = self.content(names) if count else b""
        self.names = [text(table, h[0]) for h in self.headers]

    def content(self, index):
        _, kind, offset, size, _ = self.headers[index]
        if kind == SHT_NOBITS:
            return b""
        if offset + size > len(self.data):
            raise ValueError("truncated ELF file")
        return self.data[offset:offset + size]

    def sections(self):
        found = {}
        for i, name in enumerate(self.names):
            found.setdefault(name, []).append(self.content(i))
        return found

    def section(self, name):
        return self.content(self.names.index(name)) if name in self.names else b""

    def symbols(self, table=".symtab"):
        """Yield (name, section index, weak) for every named symbol. Index 0 means undefined."""
        if table not in self.names:
            return
        index = self.names.index(table)
        strings = self.content(self.headers[index][4])
        for name, info, _, shndx, _, _ in struct.iter_unpack("<IBBHQQ", self.content(index)):
            if name:
                yield text(strings, name), shndx, info >> 4 == 2

    def dynamic(self, tag):
        if ".dynamic" not in self.names:
            return []
        index = self.names.index(".dynamic")
        strings = self.content(self.headers[index][4])
        return [text(strings, value) for t, value in struct.iter_unpack("<QQ", self.content(index)) if t == tag]

    def modinfo(self):
        info = {}
        for item in self.section(".modinfo").split(b"\0"):
            key, sep, value = item.decode(errors="replace").partition("=")
            if sep:
                info.setdefault(key, []).append(value)
        return info

    def versions(self):
        """Symbol checksums the module was built against: {symbol: crc}."""
        found = {name.split(b"\0")[0].decode(): crc & 0xFFFFFFFF
                 for crc, name in struct.iter_unpack("<Q56s", self.section("__versions"))}
        long_names = [n.decode() for n in self.section("__version_ext_names").split(b"\0") if n]
        crcs = [c for c, in struct.iter_unpack("<I", self.section("__version_ext_crcs"))]
        return {**found, **dict(zip(long_names, crcs))}


def text(table, offset):
    return table[offset:table.index(b"\0", offset)].decode(errors="replace")
