"""At the first start: which drivers should be loaded, on OxygenOS and on ours, and are not?

adb shell cat /proc/modules | python3 scripts/compare_drivers.py WORK_DIR

Exit code 0: none are missing. 1: some are, and they are listed. 2: no answer.
"""
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
STOCK = REPO / "kernel/baseline"
FEWEST = 100  # a normal start loads hundreds


def names(path):
    """Driver names as /proc/modules writes them, from a load list, a blocklist or our list of drivers to leave out."""
    lines = [line.split("#")[0].removeprefix("blocklist ").split() for line in path.read_text().splitlines()]
    return {line[0].rsplit("/", 1)[-1].removesuffix(".ko").replace("-", "_") for line in lines if line}


def expected(work):
    kernel = work / "kernel-C"
    # system_dlkm blocks only its own copies: the phone loads its own zram from vendor_dlkm.
    ours = names(kernel / "modules.load.system_dlkm") - names(kernel / "system_dlkm.modules.blocklist")
    ours |= names(kernel / "modules.load.vendor_boot") | names(kernel / "modules.load.vendor_dlkm")
    stock = set().union(*(names(STOCK / f"{place}.modules.load") for place in ("system_dlkm", "vendor_boot", "vendor_dlkm")))
    unwanted = names(REPO / "device/exclude_drivers.txt") | names(work / "grapheneos/device/oneplus/sm8850-common/modules.blocklist")
    return (ours & stock) - unwanted


def main():
    loaded = {line.split()[0] for line in sys.stdin if " Live " in line}
    if len(loaded) < FEWEST:
        print(f"The phone's drivers could not be read: only {len(loaded)} found", file=sys.stderr)
        return 2
    try:
        wanted = expected(pathlib.Path(sys.argv[1]))
    except OSError as error:
        print(error, file=sys.stderr)
        return 2
    missing = sorted(wanted - loaded)
    print(f"{len(loaded)} drivers are loaded. " + ("These are missing:" if missing else f"Every driver we expect is there ({len(wanted)})"))
    print("\n".join(missing), end="\n" if missing else "")
    return bool(missing)


if __name__ == "__main__":
    sys.exit(main())
