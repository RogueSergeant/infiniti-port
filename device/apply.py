"""Turn a synced GrapheneOS tree into the infiniti port: patches, blocklist, extra files, kernel, throwaway AVB key.

apply.py SOURCE_TREE KERNEL_DIR
apply.py --patches-only SOURCE_TREE
apply.py --firmware-only SOURCE_TREE   only leave out the partition firmware; also for plain LineageOS

Each patched repository must be at its pinned commit and either untouched or exactly as an earlier run left it.
Patches must apply without fuzz or moved lines. KERNEL_DIR holds:
  Image  dtbo.img  dtb/*.dtb  modules/**/*.ko  system_dlkm.modules.blocklist
  modules.load.{system_dlkm,vendor_boot,recovery,vendor_dlkm}
  include/  (output of make headers_install, with the audio and display driver headers)
"""
import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIRMWARE_REPO, FIRMWARE = "vendor/oneplus/infiniti", ("Android.mk", "BoardConfigVendor.mk", "radio")
FIRMWARE_PATCH = "device/oneplus/infiniti", "0001-no-firmware.patch"
KERNEL = "vendor/oneplus/infiniti-kernel"
HEADERS = "vendor/oneplus/infiniti-kernel-headers"
PLACES = ("system_dlkm", "vendor_boot", "recovery", "vendor_dlkm")
COMMON = "device/oneplus/sm8850-common"
TREE_LISTS = {"modules.load": "vendor_dlkm", "modules.load.vendor_boot": "vendor_boot", "modules.load.recovery": "recovery"}
STATE = ".infiniti-applied.json"
HOSTS_REPO, HOSTS = "system/core", "rootdir/etc/hosts"
HOSTS_SOURCES = "out/infiniti-hosts"
AVB_KEY = "out/infiniti-avb-build.pem"
NEEDED_HEADERS = ("linux/msm_ipa.h", "linux/qti-smmu-proxy.h", "audio/linux/msm_audio.h", "display/drm/sde_drm.h")
HEADERS_BP = """// Kernel headers that Android's C library does not already provide.
cc_library_headers {
    name: "generated_kernel_headers",
    vendor_available: true,
    recovery_available: true,
    export_include_dirs: ["include", "include/audio", "include/display"],
}

cc_defaults {
    name: "generated_kernel_header_defaults",
    vendor_available: true,
    recovery_available: true,
    header_libs: ["generated_kernel_headers"],
    export_header_lib_headers: ["generated_kernel_headers"],
}
"""


class ApplyError(Exception):
    pass


def git(repo, *args, env=None):
    run = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env={**os.environ, **(env or {})})
    if run.returncode:
        raise ApplyError(f"{repo}: git {args[0]}: {run.stderr.strip()}")
    return run.stdout


def pins(port):
    found = dict(line.split() for line in (port / "patches/pins.txt").read_text().splitlines() if line[:1] not in ("", "#"))
    for node in ET.parse(port / "manifest/infiniti.xml").iter("project"):
        found[node.get("path")] = node.get("revision")
    return found


def removals(port):
    found = {}
    for line in (port / "device/remove.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            repo, path = line.split()
            found.setdefault(repo, []).append(path)
    return found


def plan(port):
    """{repository: [patches]}, including repositories where files are only removed."""
    found = {repo: [] for repo in removals(port)}
    for root in (port / "patches", port / "device/patches"):
        for patch in sorted(root.rglob("*.patch")):
            found.setdefault(str(patch.parent.relative_to(root)), []).append(patch)
    unknown = found.keys() - pins(port).keys()
    if unknown:
        raise ApplyError(f"no pinned commit for {sorted(unknown)}")
    return found


def snapshot(repo):
    """Tree id of everything in the working directory, ignored files included."""
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        shutil.copy(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "index").strip(), index)
        env = {"GIT_INDEX_FILE": str(index)}
        git(repo, "add", "-A", "-f", ".", env=env)
        return git(repo, "write-tree", env=env).strip()


def check_repo(repo, pin, applied):
    """True if an earlier run already changed it."""
    head = git(repo, "rev-parse", "HEAD").strip()
    if head != pin:
        raise ApplyError(f"{repo}: at {head}, expected {pin}")
    now = snapshot(repo)
    if now == git(repo, "rev-parse", "HEAD^{tree}").strip():
        return False
    if now == applied:
        return True
    raise ApplyError(f"{repo}: has changes that are not from this script")


def apply(repo, patches, *options):
    """As one stream, so that a later patch may change a file that an earlier one changed."""
    return subprocess.run(["git", "-C", str(repo), "apply", *options], input="".join(p.read_text() for p in patches),
                          capture_output=True, text=True)


def check_patches(repo, patches, removed):
    absent = [n for n in removed if not os.path.lexists(repo / n)]
    if absent:
        raise ApplyError(f"{repo}: listed for removal but not there: {absent}")
    if patches:
        run = apply(repo, patches, "--check", "--verbose")
        if run.returncode or "(offset" in run.stderr or "with fuzz" in run.stderr:
            raise ApplyError(f"{repo}: patches do not apply exactly: {run.stderr.strip()}")


def patch_repo(repo, patches, removed):
    for name in removed:
        path = repo / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    if patches:
        run = apply(repo, patches, "--whitespace=nowarn")
        if run.returncode:
            raise ApplyError(f"{repo}: {run.stderr.strip()}")


def firmware_plan(port):
    """The part of the plan that removes firmware, and nothing else."""
    repo, name = FIRMWARE_PATCH
    absent = set(FIRMWARE) - set(removals(port).get(FIRMWARE_REPO, []))
    if absent:
        raise ApplyError(f"device/remove.txt does not list the firmware: {sorted(absent)}")
    return {repo: [port / "device/patches" / repo / name], FIRMWARE_REPO: []}, {FIRMWARE_REPO: list(FIRMWARE)}


def make_hosts(top, port):
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "hosts"
        target.write_text(git(top / HOSTS_REPO, "show", f"HEAD:{HOSTS}"))
        run = subprocess.run([sys.executable, "-I", str(port / "hosts/generate.py"), str(target), str(top / HOSTS_SOURCES)],
                             capture_output=True, text=True)
        if run.returncode:
            raise ApplyError(f"blocklist: {run.stderr.strip()}")
        return target.read_text()


def patch_all(top, port, firmware_only=False):
    state = top / STATE
    applied = json.loads(state.read_text()) if state.exists() else {}
    known = pins(port)
    work, removed = firmware_plan(port) if firmware_only else (plan(port), removals(port))
    missing = [r for r in work if not (top / r).is_dir()]
    if missing:
        raise ApplyError(f"missing repositories: {missing}")
    # A repository that an older version of this port changed must be put back too.
    again = {r: check_repo(top / r, known[r], applied.get(r)) for r in [*work, *(set(applied) - set(work))]}
    for repo, changed in again.items():
        if changed:
            git(top / repo, "reset", "-q", "--hard")
            git(top / repo, "clean", "-ffdxq")
    for repo, patches in work.items():
        check_patches(top / repo, patches, removed.get(repo, []))
    hosts = make_hosts(top, port) if HOSTS_REPO in work else None
    result = {}
    for repo, patches in work.items():
        patch_repo(top / repo, patches, removed.get(repo, []))
        if repo == HOSTS_REPO:
            (top / repo / HOSTS).write_text(hosts)
        result[repo] = snapshot(top / repo)
        state.write_text(json.dumps({**applied, **result}, indent=1))
    state.write_text(json.dumps(result, indent=1))
    return len(result)


def copy_overlay(top, port):
    for source in sorted((port / "device/overlay").rglob("*")):
        if source.is_file():
            target = top / source.relative_to(port / "device/overlay")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source, target)


def load_list(path):
    return [line.split("/")[-1] for line in path.read_text().split()]


def read_driver(path):
    """(drivers it needs, drivers it wants first, symbols it needs, symbols it provides), read from a built .ko."""
    data = path.read_bytes()
    try:
        if data[:6] != b"\x7fELF\x02\x01":
            raise ValueError
        offset, = struct.unpack_from("<Q", data, 40)
        size, count, index = struct.unpack_from("<3H", data, 58)
        heads = [struct.unpack_from("<2I4Q2I2Q", data, offset + i * size) for i in range(count)]

        def text(section, start):
            begin = heads[section][4] + start
            return data[begin:data.index(b"\0", begin)].decode()
        info, = [data[h[4]:h[4] + h[5]] for h in heads if text(index, h[0]) == ".modinfo"]
        table, = [h for h in heads if h[1] == 2]
        needs, provides = set(), set()
        for name, _, _, section, _, _ in struct.iter_unpack("<I2BH2Q", data[table[4]:table[4] + table[5]]):
            symbol = text(table[6], name)
            if section == 0:
                needs.add(symbol)
            elif symbol.startswith("__ksymtab_"):
                provides.add(symbol.removeprefix("__ksymtab_"))
    except (ValueError, IndexError, struct.error) as error:
        raise ApplyError(f"cannot read driver {path.name}") from error
    depends, wants = set(), set()
    for line in info.decode(errors="replace").split("\0"):
        key, _, value = line.partition("=")
        if key in ("depends", "softdep", "weakdep"):
            names = {module_name(n) for n in re.split(r"[,\s]+", value) if n and not n.endswith(":")}
            (depends if key == "depends" else wants).update(names)
    return depends, wants, needs - {""}, provides


def module_name(name):
    return name.removesuffix(".ko").replace("-", "_")


def read_excluded(path):
    """{driver: the load list it is taken out of, or None}"""
    excluded = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, place, reason = (line.split(maxsplit=2) + ["", ""])[:3]
        if not name.endswith(".ko") or place not in ("-", *PLACES[1:]) or not reason or name in excluded:
            raise ApplyError(f"{path.name}: bad line: {line}")
        excluded[name] = None if place == "-" else place
    return excluded


def leave_out(files, drivers, lists, excluded):
    """Remove the excluded drivers, or stop if something that stays wants one."""
    problems = []
    for place, names in lists.items():
        problems += [f"{n} is in the {place} load list" for n in names if n in excluded and excluded[n] != place]
        names[:] = [n for n in names if excluded.get(n) != place]
    gone = {name: drivers[name][3] for name in files if name in excluded}
    kept = set().union(*(drivers[name][3] for name in files if name not in gone))
    for name in files.keys() - gone.keys():
        depends, wants, needs, _ = drivers[name]
        problems += [f"{name} needs {other}" for other, provides in gone.items()
                     if module_name(other) in depends | wants or needs & (provides - kept)]
    if problems:
        raise ApplyError(f"drivers in exclude_drivers.txt are still wanted: {sorted(problems)}")
    return {name: path for name, path in files.items() if name not in gone}


def check_reach(drivers, folders, first):
    """Each driver's needs must be loaded by then, or be in a folder it can load from. first is what a normal start loads
    from the ramdisk, which also holds drivers that only recovery loads."""
    system, ramdisk, vendor = (set(folders[p]) for p in ("system_dlkm", "vendor_ramdisk", "vendor_dlkm"))
    problems = []
    for stage, names, reach in (("vendor_boot", first, first), ("recovery", ramdisk, ramdisk), ("system_dlkm", system, system),
                                ("vendor_dlkm", vendor, vendor | system | first)):
        found = {module_name(n) for n in reach}
        problems += [f"{stage}: {n} needs {d}" for n in sorted(names) for d in sorted(drivers[n][0] - found)]
    if problems:
        raise ApplyError(f"drivers that could not load: {problems}")


def check_tree_lists(top, lists):
    """Android loads what the device tree's lists say, but we check the kernel folder's, so they must be the same.
    system_dlkm has no list in the device tree: the build uses the one we copy from the kernel folder."""
    if not (top / COMMON).is_dir():  # only in tests: patch_all stops without it
        return
    for name, place in TREE_LISTS.items():
        path = top / COMMON / name
        if not path.is_file():
            raise ApplyError(f"{COMMON}/{name} is missing")
        tree, kernel = load_list(path), lists[place]
        if tree != kernel:
            detail = (f"only in the device tree {sorted(set(tree) - set(kernel))}, only in the kernel folder {sorted(set(kernel) - set(tree))}"
                      if set(tree) != set(kernel) else "the order or number of entries differs")
            raise ApplyError(f"{COMMON}/{name} does not match the kernel's {place} load list: {detail}")


def sort_modules(kernel, excluded):
    """({folder: {name: file}}, {place: load list without excluded drivers}). Drivers in no list go to vendor_dlkm, where the vendor can load them on demand."""
    files = {}
    for path in sorted(kernel.glob("modules/**/*.ko")):
        if path.name in files:
            raise ApplyError(f"two copies of {path.name}")
        files[path.name] = path
    lists = {place: load_list(kernel / f"modules.load.{place}") for place in PLACES}
    absent = sorted({n for names in lists.values() for n in names} - files.keys())
    if absent:
        raise ApplyError(f"drivers listed but not built: {absent}")
    drivers = {name: read_driver(path) for name, path in files.items()}
    files = leave_out(files, drivers, lists, excluded)
    system, ramdisk = set(lists["system_dlkm"]), {*lists["vendor_boot"], *lists["recovery"]}
    vendor = set(lists["vendor_dlkm"]) | (files.keys() - system - ramdisk)
    folders = {place: {n: files[n] for n in sorted(names)}
               for place, names in (("system_dlkm", system), ("vendor_ramdisk", ramdisk), ("vendor_dlkm", vendor))}
    check_reach(drivers, folders, set(lists["vendor_boot"]))
    return folders, lists


def fresh(path):
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def import_kernel(top, kernel):
    needed = ["Image", "dtbo.img", "system_dlkm.modules.blocklist", *(f"include/{h}" for h in NEEDED_HEADERS),
              *(f"modules.load.{p}" for p in PLACES)]
    absent = [n for n in needed if not (kernel / n).is_file()]
    trees = sorted(kernel.glob("dtb/*.dtb"))
    if absent or not trees:
        raise ApplyError(f"kernel folder lacks {absent or 'dtb/*.dtb'}")
    folders, lists = sort_modules(kernel, read_excluded(HERE / "exclude_drivers.txt"))
    check_tree_lists(top, lists)
    out = fresh(top / KERNEL)
    for name in ("Image", "dtbo.img", "system_dlkm.modules.blocklist", "modules.load.system_dlkm"):
        shutil.copy(kernel / name, out / name)
    (out / "dtb").mkdir()
    for path in trees:
        shutil.copy(path, out / "dtb")
    for place, modules in folders.items():
        if not modules:
            raise ApplyError(f"no drivers for {place}")
        (out / place).mkdir()
        for name, path in modules.items():
            shutil.copy(path, out / place / name)


def import_headers(top, include):
    bionic = top / "bionic/libc/kernel"
    system = [bionic / p for p in ("uapi", "uapi/asm-arm64", "android/uapi")]
    if not all(p.is_dir() for p in system):
        raise ApplyError("Android's own kernel headers are missing")
    out = fresh(top / HEADERS)
    for path in sorted(include.rglob("*.h")):
        name = path.relative_to(include)
        if not any((folder / name).is_file() for folder in system):
            (out / "include" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, out / "include" / name)
    (out / "Android.bp").write_text(HEADERS_BP)


def make_avb_key(top):
    key = top / AVB_KEY
    if key.exists():
        return
    key.parent.mkdir(exist_ok=True)
    descriptor = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    data = subprocess.run(["openssl", "genrsa", "4096"], check=True, capture_output=True).stdout
    with os.fdopen(descriptor, "wb") as f:
        f.write(data)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--patches-only", action="store_true")
    parser.add_argument("--firmware-only", action="store_true")
    parser.add_argument("source", type=Path)
    parser.add_argument("kernel", type=Path, nargs="?")
    args = parser.parse_args(argv)
    partial = args.patches_only or args.firmware_only
    if not partial and not args.kernel:
        parser.error("KERNEL_DIR is needed")
    top = args.source.resolve()
    try:
        count = patch_all(top, HERE.parent, args.firmware_only)
        if not args.firmware_only:
            copy_overlay(top, HERE.parent)
        if not partial:
            import_kernel(top, args.kernel.resolve())
            import_headers(top, args.kernel.resolve() / "include")
            make_avb_key(top)
    except (ApplyError, OSError) as error:
        sys.exit(str(error))
    print(f"{count} repositories patched")


if __name__ == "__main__":
    main()
