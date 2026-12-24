"""List symbols stock drivers import that this build does not export.

Usage: check_symbols.py Module.symvers core_symbols_needed.txt
Prints each one, and fails on any that is not in KNOWN.
"""
import sys


# Google added this scheduler hook after our base. Of the stock drivers only
# oplus_bsp_sched_ext uses it, and LineageOS does not build that driver.
KNOWN = {"__tracepoint_android_vh_sca_migrate_same"}


def exported(symvers):
    return {line.split("\t")[1] for line in symvers.splitlines() if line}


def main():
    symvers, needed = (open(p).read() for p in sys.argv[1:])
    names = exported(symvers)
    if not names:
        sys.exit("no exported symbols")
    if not needed.split():
        sys.exit("no needed symbols")
    missing = [name for name in needed.split() if name not in names]
    print(*missing, sep="\n")
    new = [name for name in missing if name not in KNOWN]
    if new:
        sys.exit(f"{len(new)} symbols that stock drivers need are newly missing: {' '.join(new[:20])}")


if __name__ == "__main__":
    main()
