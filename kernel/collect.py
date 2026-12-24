"""Turn a Kleaf dist folder into the layout scripts/check_modules.py reads.

Usage: collect.py DIST LISTS OUT
LISTS holds modules.load.vendor_dlkm, .vendor_boot and .recovery.
"""
import pathlib
import re
import shutil
import struct
import sys

import baseline

PLACES = ("system_dlkm", "vendor_dlkm", "vendor_boot", "recovery")


def names(text):
    return [n if n.endswith(".ko") else f"{n}.ko" for n in (baseline.base(line) for line in text.splitlines() if line.strip())]


def exports_with_checksums(data):
    """Return {symbol: (checksum, export type)} from a built .ko."""
    offset, = struct.unpack_from("<Q", data, 40)
    size, count, index = struct.unpack_from("<3H", data, 58)
    headers = [struct.unpack_from("<2I4Q2I2Q", data, offset + i * size) for i in range(count)]

    def text(section, start):
        begin = headers[section][4] + start
        return data[begin:data.index(b"\0", begin)].decode()

    section_names = [text(index, h[0]) for h in headers]
    symtab = next(h for h in headers if h[1] == 2)
    kinds, sums = {}, {}
    for name, _, _, section, value, _ in struct.iter_unpack("<I2BH2Q", data[symtab[4]:symtab[4] + symtab[5]]):
        symbol = text(symtab[6], name)
        if not 0 < section < count:
            continue
        if symbol.startswith("__ksymtab_"):
            kinds[symbol.removeprefix("__ksymtab_")] = "EXPORT_SYMBOL_GPL" if "_gpl" in section_names[section] else "EXPORT_SYMBOL"
        elif symbol.startswith("__crc_"):
            sums[symbol.removeprefix("__crc_")] = struct.unpack_from("<I", data, headers[section][4] + value)[0]
    if kinds.keys() - sums.keys():
        raise ValueError(f"no checksum for {sorted(kinds.keys() - sums.keys())[:3]}")
    return {symbol: (sums[symbol], kind) for symbol, kind in kinds.items()}


def release(image):
    found = set(re.findall(rb"Linux version (\d[^ \0]*) \(", image))
    if len(found) != 1:
        raise ValueError(f"expected one version in Image, found {len(found)}")
    return found.pop().decode()


def main():
    dist, lists, out = map(pathlib.Path, sys.argv[1:])
    image = (dist / "Image").read_bytes()
    version = release(image)
    modules = {p.name: p.read_bytes() for p in sorted(dist.glob("*.ko"))}
    symvers = [line for line in (dist / "vmlinux.symvers").read_text().splitlines() if line]
    owner = {line.split("\t")[1]: "vmlinux" for line in symvers}
    problems = []
    for name, data in modules.items():
        built_for = baseline.read_module(data)[2].split()[0]
        if built_for != version:
            problems.append(f"{name} was built for {built_for}, not {version}")
        for symbol, (checksum, kind) in exports_with_checksums(data).items():
            if symbol in owner:
                problems.append(f"{symbol} is exported by {owner[symbol]} and {name}")
            owner[symbol] = name
            symvers.append(f"0x{checksum:08x}\t{symbol}\t{name.removesuffix('.ko')}\t{kind}\t")
    loads = {}
    for place in PLACES:
        source = dist / "system_dlkm.modules.load" if place == "system_dlkm" else lists / f"modules.load.{place}"
        loads[place] = names(source.read_text())
        if not loads[place]:
            problems.append(f"{place} has an empty load list")
        problems += [f"{place} wants {n}, which was not built" for n in loads[place] if n not in modules]
    if problems:
        sys.exit("\n".join(problems))

    (out / "modules").mkdir(parents=True)
    (out / "Image").write_bytes(image)
    (out / "kernel.release").write_text(version + "\n")
    (out / "Module.symvers").write_text("\n".join(symvers) + "\n")
    for name, data in modules.items():
        (out / "modules" / name).write_bytes(data)
    for place, load in loads.items():
        baseline.write(out / f"modules.load.{place}", load)
    for name in ("dtb.img", "dtbo.img"):
        shutil.copy(dist / name, out / name)
    print(f"{version}: {len(modules)} drivers, {len(symvers)} symbols")


if __name__ == "__main__":
    main()
