"""Turn a Kleaf dist folder into the layout scripts/check_modules.py and device/apply.py read.

Usage: collect.py DIST LISTS AUDIO OUT
LISTS holds modules.load.vendor_dlkm, .vendor_boot and .recovery.
AUDIO is the audio driver's include/uapi/audio source folder.
"""
import pathlib
import re
import shutil
import struct
import sys
import tarfile

import baseline

# video.ko is a second build of the video driver, with the same exported names as msm_video.ko.
# Stock and LineageOS's load lists use only msm_video.ko, and no driver needs video.ko.
LEFT_OUT = {"video.ko"}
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


def section(data, wanted):
    """Return the contents of one section of a .ko, or nothing if it is absent."""
    offset, = struct.unpack_from("<Q", data, 40)
    size, count, index = struct.unpack_from("<3H", data, 58)
    headers = [struct.unpack_from("<2I4Q2I2Q", data, offset + i * size) for i in range(count)]
    for h in headers:
        start = headers[index][4] + h[0]
        if data[start:data.index(b"\0", start)].decode() == wanted:
            return data[h[4]:h[4] + h[5]]
    return b""


def release(image):
    found = set(re.findall(rb"Linux version (\d[^ \0]*) \(", image))
    if len(found) != 1:
        raise ValueError(f"expected one version in Image, found {len(found)}")
    return found.pop().decode()


def merge_symbols(dist, modules):
    """Return (Module.symvers lines, problems) for the core kernel and every driver."""
    lines = [line for line in (dist / "vmlinux.symvers").read_text().splitlines() if line]
    owner = {line.split("\t")[1]: "vmlinux" for line in lines}
    if not owner:
        raise ValueError("vmlinux.symvers is empty")
    problems = []
    for name, data in modules.items():
        try:
            exports = exports_with_checksums(data)
        except Exception as error:
            problems.append(f"{name} cannot be read: {error!r}")
            continue
        for symbol, (checksum, kind) in exports.items():
            if symbol in owner:
                problems.append(f"{symbol} is exported by {owner[symbol]} and {name}")
            owner[symbol] = name
            lines.append(f"0x{checksum:08x}\t{symbol}\t{name.removesuffix('.ko')}\t{kind}\t")
    return lines, problems


def device_trees(dist):
    trees = sorted(dist.glob("*.dtb"))
    if not trees or sum(p.stat().st_size for p in trees) != (dist / "dtb.img").stat().st_size:
        raise ValueError("the .dtb files do not add up to dtb.img")
    return trees


def headers(dist, audio, out):
    """Unpack the installed headers. Kleaf drops audio/ from the audio driver's, so put it back."""
    archive, = dist.glob("*_kernel-uapi-headers.tar.gz")
    with tarfile.open(archive) as tar:
        tar.extractall(out / "unpacked", filter="data")
    (out / "unpacked/usr/include").rename(out / "include")
    shutil.rmtree(out / "unpacked")
    names = [p.relative_to(audio) for p in sorted(audio.rglob("*.h"))]
    if not names:
        raise ValueError(f"no audio headers in {audio}")
    for name in names:
        target = out / "include/audio" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        (out / "include" / name).rename(target)


def main():
    dist, lists, audio, out = map(pathlib.Path, sys.argv[1:])
    image = (dist / "Image").read_bytes()
    version = release(image)
    modules = {p.name: p.read_bytes() for p in sorted(dist.glob("*.ko")) if p.name not in LEFT_OUT}
    symvers, problems = merge_symbols(dist, modules)
    for name, data in modules.items():
        built_for = baseline.read_module(data)[2].split()[0]
        if built_for != version:
            problems.append(f"{name} was built for {built_for}, not {version}")
    trees = device_trees(dist)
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
    for name in ("dtb.img", "dtbo.img", "system_dlkm.modules.blocklist"):
        shutil.copy(dist / name, out / name)
    (out / "dtb").mkdir()
    for tree in trees:
        shutil.copy(tree, out / "dtb")
    headers(dist, audio, out)
    print(f"{version}: {len(modules)} drivers, {len(symvers)} symbols")


if __name__ == "__main__":
    main()
