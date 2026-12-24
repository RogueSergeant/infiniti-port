"""Compiles the patched anti-rollback tool for this computer and runs it on made-up and stock images."""
import os
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

TOOL = "hardware/qcom-caf/common/xbl_config_arb_check/main.cpp"
CXX = shutil.which("clang++") or shutil.which("g++")
pytestmark = pytest.mark.skipif(not (os.environ.get("PORT_TREE") and CXX), reason="needs PORT_TREE and a C++ compiler")
LOGGING = """#pragma once
#include <cerrno>
#include <cstring>
#include <iostream>
#include <sstream>
enum Severity { INFO, ERROR };
struct Line {
    std::ostringstream text; int error;
    explicit Line(int e) : error(e) {}
    ~Line() { if (error) text << ": " << strerror(error); std::cout << text.str() << std::endl; }
};
#define LOG(severity) (static_cast<void>(severity), Line(0)).text
#define PLOG(severity) (static_cast<void>(severity), Line(errno)).text
namespace android::base { inline void StdioLogger() {} inline void SetLogger(void (*)()) {} }
"""
FILE = """#pragma once
#include <cerrno>
#include <cstdio>
#include <string>
namespace android::base {
inline bool ReadFileToString(const std::string& path, std::string* out, bool) {
    FILE* f = fopen(path.c_str(), "rb");
    if (!f) return false;
    char buf[4096]; size_t n;
    while ((n = fread(buf, 1, sizeof(buf), f)) > 0) out->append(buf, n);
    bool ok = !ferror(f); int e = errno; fclose(f); errno = e;
    return ok;
}
}
"""
ELF = """#pragma once
#include <cstdint>
#define ELFMAG "\\177ELF"
#define SELFMAG 4
#define EI_CLASS 4
#define ELFCLASS64 2
#define PT_NULL 0
struct Elf64_Ehdr { unsigned char e_ident[16]; uint16_t e_type, e_machine; uint32_t e_version; uint64_t e_entry, e_phoff, e_shoff;
                    uint32_t e_flags; uint16_t e_ehsize, e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx; };
struct Elf64_Phdr { uint32_t p_type, p_flags; uint64_t p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align; };
"""


@pytest.fixture(scope="module")
def tool(tmp_path_factory):
    work = tmp_path_factory.mktemp("arb")
    (work / "android-base").mkdir()
    for name, text in (("android-base/logging.h", LOGGING), ("android-base/file.h", FILE), ("elf.h", ELF)):
        (work / name).write_text(text)
    source = (Path(os.environ["PORT_TREE"]) / TOOL).read_text()
    assert source.count("/dev/block/by-name/") == 2
    (work / "main.cpp").write_text(source.replace("/dev/block/by-name/", f"{work}/"))
    subprocess.run([CXX, "-std=c++20", "-Wall", "-Werror", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                    "-I", work, work / "main.cpp", "-o", work / "tool"], check=True)
    return work


def image(number, version=7):
    """The layout of the stock file: segment 0 is the ELF header itself, and the last one is the signature header."""
    if version == 7:
        header = struct.pack("<10I", 0, 7, 24, 0, 224, 336, 0, 0, 104, 3360) + bytes(24)
        header += struct.pack("<4I", 3, 0, number, 0) + bytes(208)
    else:
        header = struct.pack("<12I", 0, version, 0, 0, 0, 0, 0, 0, 0, 0, 0, 120) + bytes(116) + struct.pack("<I", number)
    start = 64 + 2 * 56
    elf = b"\x7fELF\x02\x01" + bytes(10) + struct.pack("<HHIQQQIHHHHHH", 2, 243, 1, 0, 64, 0, 0, 64, 56, 2, 0, 0, 0)
    segments = struct.pack("<IIQQQQQQ", 0, 0, 0, 0, 0, start, 0, 0)
    segments += struct.pack("<IIQQQQQQ", 0, 0, start, 0, 0, len(header), 0, 0)
    return elf + segments + header


def run(tool, a, b, target="1", *extra):
    for slot, data in (("a", a), ("b", b)):
        path = tool / f"xbl_config_{slot}"
        path.unlink(missing_ok=True)
        if data is not None:
            path.write_bytes(data)
    done = subprocess.run([tool / "tool", target, "3", *extra], capture_output=True, text=True)
    assert "Sanitizer" not in done.stderr and "runtime error" not in done.stderr, done.stderr
    return done.returncode, done.stdout


@pytest.mark.parametrize("version", [6, 7])
@pytest.mark.parametrize("a,b,target,passes", [
    (2, 2, "1", True), (0, 0, "0", True), (2, 3, "1", True), (3, 2, "0", True),
    (3, 2, "1", False), (2, 3, "0", False), (0, 0xFFFFFFFF, "0", False)])
def test_numbers_are_compared_the_right_way_round(tool, version, a, b, target, passes):
    code, log = run(tool, image(a, version), image(b, version), target)
    current, new = (a, b) if target == "1" else (b, a)
    assert f"arb_current: {current}, arb_target: {new}, target_slot: {target}" in log
    assert (code == 0, "anti-rollback check passed" in log) == (passes, passes)
    assert ("update stopped: the firmware in the target slot is older" in log) != passes


def test_padding_after_the_image_is_ignored(tool):
    assert run(tool, image(1) + bytes(4096), image(1) + b"\xff" * 4096)[0] == 0


def patched(data, offset, fmt, value):
    data = bytearray(data)
    struct.pack_into(fmt, data, offset, value)
    return bytes(data)


GOOD = image(1)
BAD = {
    "missing": (None, "cannot open or read"),
    "empty": (b"", "is truncated"),
    "short elf header": (GOOD[:40], "is truncated"),
    "short segment table": (GOOD[:100], "is truncated"),
    "short signature header": (GOOD[:-150], "is truncated"),
    "one byte short": (GOOD[:-1], "is truncated"),
    "blank partition": (bytes(8192), "is not a 64-bit ELF"),
    "erased partition": (b"\xff" * 8192, "is not a 64-bit ELF"),
    "32-bit": (patched(GOOD, 4, "B", 1), "is not a 64-bit ELF"),
    "segment size": (patched(GOOD, 54, "<H", 32), "is not a 64-bit ELF"),
    "segment table far away": (patched(GOOD, 32, "<Q", 2**64 - 8), "is truncated"),
    "segment far away": (patched(GOOD, 64 + 56 + 8, "<Q", 2**64 - 1), "is truncated"),
    "segment too long": (patched(GOOD, 64 + 56 + 32, "<Q", 2**63), "is truncated"),
    "no segments": (patched(GOOD, 56, "<H", 0), "no signature header"),
    "no signature segment": (patched(GOOD, 64 + 56, "<I", 1), "no signature header"),
    "unknown version": (patched(GOOD, 176 + 4, "<I", 8), "no signature header"),
    "wrong size": (patched(GOOD, 176 + 16, "<I", 200), "no signature header"),
}


@pytest.mark.parametrize("name", BAD)
@pytest.mark.parametrize("slot", ["a", "b"])
@pytest.mark.parametrize("target", ["0", "1"])
def test_anything_unreadable_stops_the_update(tool, name, slot, target):
    data, cause = BAD[name]
    code, log = run(tool, *((data, GOOD) if slot == "a" else (GOOD, data)), target)
    assert code == 1 and "passed" not in log
    line = next(x for x in log.splitlines() if "update stopped" in x)
    assert cause in line and f"xbl_config_{slot}" in line


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root can read everything")
def test_no_permission_stops_the_update(tool):
    run(tool, GOOD, GOOD)
    (tool / "xbl_config_b").chmod(0)
    done = subprocess.run([tool / "tool", "1", "3"], capture_output=True, text=True)
    assert done.returncode == 1 and "Permission denied" in done.stdout and "xbl_config_b" in done.stdout


def test_arguments(tool):
    assert run(tool, GOOD, GOOD, "1", "1")[0] == 0, "update_engine adds this when it runs the step on its own"
    for target in ("", "2", "a", "10"):
        code, log = run(tool, GOOD, GOOD, target)
        assert code == 1 and "update stopped: usage" in log
    assert subprocess.run([tool / "tool", "1"], capture_output=True).returncode == 1


@pytest.mark.skipif(not os.environ.get("PORT_XBL_CONFIG"), reason="PORT_XBL_CONFIG must point to a stock xbl_config.img")
def test_stock_image(tool):
    stock = Path(os.environ["PORT_XBL_CONFIG"]).read_bytes()
    code, log = run(tool, stock, stock + bytes(65536))
    assert code == 0 and "arb_current: 0, arb_target: 0" in log
    assert run(tool, stock, stock[:-5000])[0] == 1
