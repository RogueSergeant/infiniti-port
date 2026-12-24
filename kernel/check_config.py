"""Check a resolved arm64 .config has the intended address space and page size.

Usage: check_config.py CONFIG 39|48 [DEFCONFIG]
With DEFCONFIG, also check that Kconfig kept every requested value.
"""
import re
import sys

LEVELS = {"39": "3", "48": "4"}
RND_BITS = {"39": "18", "48": "33"}


def parse(text):
    config = {}
    for line in text.splitlines():
        if m := re.fullmatch(r"(CONFIG_\w+)=(.*)", line):
            config[m[1]] = m[2]
        elif m := re.fullmatch(r"# (CONFIG_\w+) is not set", line):
            config[m[1]] = "n"
    return config


def problems(config, va, defconfig=None):
    wanted = {
        "CONFIG_ARM64": "y", "CONFIG_ARM64_4K_PAGES": "y", "CONFIG_PAGE_SHIFT": "12",
        "CONFIG_ARM64_VA_BITS": va, f"CONFIG_ARM64_VA_BITS_{va}": "y",
        "CONFIG_PGTABLE_LEVELS": LEVELS[va], "CONFIG_ARCH_MMAP_RND_BITS": RND_BITS[va],
        "CONFIG_SECURITY_SELINUX": "y", "CONFIG_COMPAT": "y",
    }
    wanted |= {f"CONFIG_ARM64_VA_BITS_{other}": "n" for other in LEVELS if other != va}
    wanted |= {"CONFIG_ARM64_16K_PAGES": "n", "CONFIG_ARM64_64K_PAGES": "n"}
    wanted |= defconfig or {}
    return [f"{key} is {config.get(key, 'n')}, wanted {value}"
            for key, value in wanted.items() if config.get(key, "n") != value]


def main():
    path, va, *rest = sys.argv[1:]
    defconfig = parse(open(rest[0]).read()) if rest else None
    found = problems(parse(open(path).read()), va, defconfig)
    if found:
        sys.exit("\n".join(found))
    print(f"VA{va}, {LEVELS[va]} levels, 4K pages")


if __name__ == "__main__":
    main()
