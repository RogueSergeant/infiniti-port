"""Check a kernel build folder: every driver present, no missing or mismatched symbols, usable load order.

check_modules.py KERNEL_DIR [EXPECTED_DIR]

KERNEL_DIR holds kernel.release, Module.symvers, modules/*.ko and modules.load.<place> lists.
EXPECTED_DIR may hold modules.load.<place> files whose names and order must match exactly.
"""
import collections
import pathlib
import re
import sys

import check_boot
import elf64

# What is already loaded, or loadable, when each list runs.
PLACES = {"system_dlkm": ("system_dlkm",), "vendor_boot": ("vendor_boot",), "recovery": ("recovery",),
          "vendor_dlkm": ("vendor_dlkm", "system_dlkm", "vendor_boot")}


def read_load_list(path):
    return [line.strip().rsplit("/", 1)[-1] for line in path.read_text().splitlines()
            if line.strip() and not line.startswith("#")]


def read_symvers(path):
    symbols = collections.defaultdict(set)
    for line in path.read_text().splitlines():
        crc, symbol = line.split("\t")[:2]
        symbols[symbol].add(int(crc, 16))
    return symbols


def canonical(name):
    return name.removesuffix(".ko").replace("-", "_")


def check_module(name, module, release, symbols):
    problems = []
    magic = module.modinfo().get("vermagic", [""])[0].split()
    if not magic or magic[0] != release or "aarch64" not in magic:
        problems.append(f"{name}: built for {' '.join(magic) or 'an unknown kernel'}, not {release}")
    versions = module.versions()
    for symbol, section, weak in module.symbols():
        if section or weak:
            continue
        if symbol not in symbols:
            problems.append(f"{name}: missing symbol {symbol}")
        elif symbol not in versions and len(symbol) < elf64.VERSION_NAME_SIZE:
            problems.append(f"{name}: no checksum for {symbol}")
    for symbol, crc in versions.items():
        if symbol in symbols and crc not in symbols[symbol]:
            problems.append(f"{name}: checksum mismatch for {symbol}")
        elif symbol not in symbols and f"{name}: missing symbol {symbol}" not in problems:
            problems.append(f"{name}: missing symbol {symbol}")
    return problems


def check_load_lists(lists, depends):
    """The loader pulls in what a driver needs, so stock lists are not in dependency order.
    What matters is that everything needed can be found; exact order is compared with EXPECTED_DIR."""
    problems = []
    for place, names in lists.items():
        for name, count in collections.Counter(names).items():
            if count > 1:
                problems.append(f"{place}: {name} listed {count} times")
        reachable = {canonical(n) for other in PLACES[place] for n in lists.get(other, [])}
        for name in names:
            for needed in depends.get(canonical(name), []):
                if needed not in reachable:
                    problems.append(f"{place}: {name} needs {needed}, which is not available there")
    return problems


def check(folder, expected=None):
    folder = pathlib.Path(folder)
    release = (folder / "kernel.release").read_text().strip()
    symbols = read_symvers(folder / "Module.symvers")
    files = sorted(folder.glob("modules/**/*.ko"))
    problems = [] if files else ["no drivers found"]
    names = collections.Counter(canonical(f.name) for f in files)
    problems += [f"{n}: more than one copy" for n, count in names.items() if count > 1]
    depends = {}
    for path in files:
        try:
            module = elf64.Elf(path.read_bytes())
            problems += check_module(path.name, module, release, symbols)
        except (ValueError, IndexError) as error:
            problems.append(f"{path.name}: unreadable: {error}")
            continue
        depends[canonical(path.name)] = [canonical(d) for d in module.modinfo().get("depends", [""])[0].split(",") if d]
    lists = {}
    for place in PLACES:
        path = folder / f"modules.load.{place}"
        if not path.exists():
            problems.append(f"modules.load.{place} is missing")
            continue
        lists[place] = read_load_list(path)
        if not lists[place]:
            problems.append(f"modules.load.{place} is empty")
        problems += [f"{place}: {n} was not built" for n in lists[place] if canonical(n) not in names]
        want = expected and pathlib.Path(expected) / path.name
        if want and read_load_list(want) != lists[place]:
            problems.append(f"{place}: drivers or load order differ from {want.name} in the expected folder")
    return problems + check_load_lists(lists, depends), len(files)


# Where the finished system keeps its drivers: (folder in the target files, list there, LineageOS's list).
FINAL_LISTS = (("VENDOR_DLKM/lib/modules", "modules.load", "modules.load"),
               ("VENDOR_BOOT/RAMDISK/lib/modules", "modules.load", "modules.load.vendor_boot"),
               ("VENDOR_BOOT/RAMDISK/lib/modules", "modules.load.recovery", "modules.load.recovery"))


def check_final(top, lineage_lists, kernel):
    """Drivers inside the finished system: LineageOS's names and order, all present, all from our kernel build.
    LineageOS's own build has no kernel folder. Its drivers must at least match each other and the kernel in boot.img."""
    top = pathlib.Path(top)
    if kernel:
        kernel = pathlib.Path(kernel)
        release = (kernel / "kernel.release").read_text().strip()
        symbols = read_symvers(kernel / "Module.symvers")
        built = {canonical(p.name) for p in kernel.glob("modules/**/*.ko")}
    else:
        try:
            release = re.search(rb"Linux version (\d\S*) \(", check_boot.read_kernel(top / "IMAGES/boot.img"))[1].decode()
        except (OSError, ValueError, TypeError) as error:
            return [f"cannot read the kernel version in boot.img: {error}"]
    problems, sums = [], {}
    for folder, name, wanted in FINAL_LISTS:
        path = top / folder / name
        if not path.is_file():
            problems.append(f"{folder}/{name} is missing")
            continue
        names = read_load_list(path)
        if names != [n.rsplit("/", 1)[-1] for n in (pathlib.Path(lineage_lists) / wanted).read_text().split()]:
            problems.append(f"{folder}/{name}: drivers or load order differ from {wanted}")
        problems += [f"{folder}: {n} is missing" for n in names if not (top / folder / n).is_file()]
    for path in sorted(top.rglob("*.ko")):
        name = str(path.relative_to(top))
        module = elf64.Elf(path.read_bytes())
        if not kernel:
            if module.modinfo().get("vermagic", [""])[0].split()[:1] != [release]:
                problems.append(f"{name}: not built for {release}, the kernel in boot.img")
            for symbol, crc in module.versions().items():
                if sums.setdefault(symbol, crc) != crc:
                    problems.append(f"{name}: expects a different {symbol} from the other drivers")
        elif canonical(path.name) not in built:
            problems.append(f"{name}: not from our kernel build")
        else:
            problems += check_module(name, module, release, symbols)
    if not list((top / "SYSTEM_DLKM").rglob("*.ko")):
        problems.append("SYSTEM_DLKM has no drivers")
    return problems


if __name__ == "__main__":
    found, count = check(*sys.argv[1:3])
    if found:
        sys.exit("\n".join(found))
    print(f"{count} drivers OK")
