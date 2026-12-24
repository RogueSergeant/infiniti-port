"""List symbols stock drivers import that this build does not export.

Usage: check_symbols.py Module.symvers core_symbols_needed.txt
This is a report, not a gate: our drivers are rebuilt from source.
"""
import sys


def exported(symvers):
    return {line.split("\t")[1] for line in symvers.splitlines() if line}


def main():
    symvers, needed = (open(p).read() for p in sys.argv[1:])
    names = exported(symvers)
    if not names:
        sys.exit("no exported symbols")
    for name in needed.split():
        if name not in names:
            print(name)


if __name__ == "__main__":
    main()
