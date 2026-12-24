import json
import os
import re
import struct
import subprocess
import sys

import pytest

import release_files as rf
import read_phone


def xbl_config(index):
    header = struct.pack("<10I", 0, 7, 24, 0, 224, 336, 0, 0, 104, 0)
    segment = header + bytes(24) + struct.pack("<3I", 3, 0, index) + bytes(212)
    program = struct.pack("<IIQQQQQQ", 0, 0x2000000, 120, 0, 0, len(segment), 0, 0)
    head = b"\x7fELF\x02".ljust(32, b"\0") + struct.pack("<Q", 64) + bytes(16) + struct.pack("<H", 1) + bytes(6)
    return head + program + segment


@pytest.fixture
def phone(tmp_path, monkeypatch):
    """A stand-in phone: files instead of partitions, and adb that runs the script on this computer."""
    images, blocks, tools = tmp_path / "images", tmp_path / "blocks", tmp_path / "bin"
    for folder in (images, blocks, tools):
        folder.mkdir()
    sizes = {}
    for name in read_phone.BOOT + read_phone.FIRMWARE:
        data = {"xbl_config": xbl_config(0), "xbl": b"..QC_IMAGE_VERSION_STRING=BOOT.NEW-1\0"}.get(name, name.encode() * 9)
        sizes[name] = len(data)
        (images / f"{name}.img").write_bytes(data)
        for slot in "ab":
            (blocks / f"{name}_{slot}").write_bytes(data + bytes(100))
    monkeypatch.setitem(read_phone.BASELINE, "stock_image_sizes", sizes)
    commands = {
        "getprop": 'case $1 in ro.boot.slot_suffix) echo _a;; *) echo "value of $1";; esac', "blockdev": 'wc -c < "$2" | tr -d " "', "lpdump": 'echo "  Name: system_a"; echo "  Secret: x"',
        "bootctl": 'case "$1 $2" in "get-snapshot-merge-status "*) echo none;; "is-slot-bootable 1") exit 1;; esac',
        "find": "echo /x/private-name.zip", "unzip": 'printf "version_name=17\\nforbid_ota=0\\nother=1\\n"',
        "su": f'echo "$@" >> {tmp_path}/su.log; case "$2" in id) echo "uid=0(root)";; sh) exec sh;; esac',
        "adb": 'case "$1" in devices) printf "List of devices attached\\nSERIAL123\\tdevice\\n";; exec-out) eval "$2";; shell) eval "$3";; *) exit 9;; esac'}
    for name, body in commands.items():
        (tools / name).write_text(f"#!/bin/sh\n{body}\n")
        (tools / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    script = read_phone.phone_script(blocks)
    monkeypatch.setattr(read_phone, "phone_script", lambda: script)
    monkeypatch.setattr(sys, "argv", ["x", str(images), str(tmp_path / "out.json")])
    phone.images, phone.blocks, phone.tools, phone.out = images, blocks, tools, tmp_path / "out.json"
    return phone


def read(phone, safe=True):
    """main() must fail exactly when it is not safe to start the first install."""
    if safe:
        read_phone.main()
    else:
        with pytest.raises(SystemExit) as stop:
            read_phone.main()
        assert "Do not start the first install" in str(stop.value)
        phone.stop = str(stop.value)
    return json.loads(phone.out.read_text())


def test_the_phone_script_only_reads():
    script = read_phone.phone_script()
    # Look at every place a command can start.
    code = re.sub(r"\d?>(/dev/null|&1)|</dev/null", "", script)
    code = re.sub(r'grep (-\w+) "[^"$`]*"', r"grep \1", code)  # search patterns are not commands
    assert ">" not in code and "`" not in code
    starts = re.findall(r"(?:^|\$\(|\||;|\bdo\b|\bwhile\b)\s*([a-z][\w-]*)", code, re.M)
    assert set(starts) <= {"echo", "getprop", "bootctl", "blockdev", "head", "sha256sum", "cut", "grep", "base64", "tr", "lpdump",
                           "read", "while", "do", "done", "find", "unzip"}
    assert "unzip -p " in code and code.count("unzip") == 1 and "-exec" not in code and "-delete" not in code
    assert set(re.findall(r"bootctl (\S+)", code)) == {"is-slot-bootable", "is-slot-marked-successful", "get-snapshot-merge-status"}
    assert set(re.findall(r"blockdev (\S+)", code)) == {"--getsize64"}
    assert subprocess.run(["sh", "-n"], input=script, text=True).returncode == 0
    assert not re.search(r"persist|modemst|fsg|fsc|userdata|serial|imei", script, re.I)


def test_same_firmware_in_both_slots(phone, capsys):
    result = read(phone)
    assert len(result["matches_17.0.2.301"]["b"]) == len(read_phone.BOOT + read_phone.FIRMWARE)
    assert result["differs_from_17.0.2.301"] == {"a": [], "b": []} and result["not_read"] == []
    assert result["rollback_index"] == {"a": 0, "b": 0} and result["versions"]["xbl_a"] == "BOOT.NEW-1"
    assert result["slots"]["a"]["is-slot-bootable"] == "yes" and result["slots"]["b"]["is-slot-bootable"] == "no"
    assert result["sizes"]["vbmeta_a"] == len(b"vbmeta" * 9) + 100
    assert result["merge"] == "none" and result["super"] == ["Name: system_a"]
    assert result["saved_package"] == ["version_name=17", "forbid_ota=0"] and "private-name" not in phone.out.read_text()
    assert "SERIAL123" not in phone.out.read_text() + capsys.readouterr().out


def test_old_firmware_in_the_other_slot(phone, capsys):
    (phone.blocks / "abl_b").write_bytes(b"old")
    (phone.blocks / "xbl_b").write_bytes(b"QC_IMAGE_VERSION_STRING=BOOT.OLD-1")
    (phone.blocks / "xbl_config_b").write_bytes(xbl_config(2) + bytes(9))
    (phone.blocks / "tz_b").unlink()
    result = read(phone, safe=False)
    assert set(result["differs_from_17.0.2.301"]["b"]) == {"abl", "xbl", "xbl_config"} and result["not_read"] == ["tz_b"]
    assert result["rollback_index"] == {"a": 0, "b": 2} and result["versions"]["xbl_b"] == "BOOT.OLD-1"
    assert "Slot b: 37 of 41" in capsys.readouterr().out


@pytest.mark.parametrize("name,data,text", [
    ("xbl_config_b", None, "xbl_config_b could not be read"), ("tz_a", None, "tz_a could not be read"),
    ("abl_b", b"old", "slot b: abl is not 17.0.2.301"), ("modem_a", b"old", "slot a: modem is not 17.0.2.301"),
    ("xbl_config_b", b"junk" * 200, "slot b: downgrade number could not be read"),
    ("xbl_config_b", xbl_config(0)[:60], "slot b: downgrade number could not be read"),
    ("xbl_config_a", xbl_config(0)[:130], "slot a: downgrade number could not be read"),
])
def test_first_install_must_not_start(phone, name, data, text):
    path = phone.blocks / name
    path.unlink()
    if data:
        path.write_bytes(data)
    read(phone, safe=False)
    assert text in phone.stop


@pytest.mark.parametrize("current,a,b,safe", [("_a", 1, 0, False), ("_a", 0, 1, True), ("_b", 0, 1, False), ("_b", 1, 0, True), ("_a", 1, 1, True),
                                              ("", 0, 0, False), ("_a", "unknown", 0, False)])
def test_downgrade_number_of_the_slot_we_install_to(current, a, b, safe):
    result = {"properties": {"ro.boot.slot_suffix": current}, "not_read": [], "rollback_index": {"a": a, "b": b},
              "matches_17.0.2.301": {"a": read_phone.FIRMWARE, "b": read_phone.FIRMWARE}}
    assert (read_phone.first_install_problems(result) == []) == safe


def test_rooted_startup_image_does_not_matter(phone, capsys):
    (phone.blocks / "boot_a").write_bytes(b"rooted")
    read(phone)
    assert "Slot check passed" in capsys.readouterr().out


def test_real_firmware_layout_is_understood():
    assert read_phone.rollback_index(xbl_config(5)) == 5
    assert read_phone.rollback_index(b"nothing useful") is None


def test_cut_or_damaged_firmware_is_unknown_not_a_crash():
    whole = xbl_config(5)
    end = 120 + 40 + 24 + 12  # where the number itself ends
    assert read_phone.rollback_index(whole[:end]) == 5
    for size in range(end):
        assert read_phone.rollback_index(whole[:size]) is None, size
    huge = b"\xff" * 8
    for at in (32, 72):  # where the table starts, and where the signed part starts
        assert read_phone.rollback_index(whole[:at] + huge + whole[at + 8:]) is None


@pytest.mark.skipif("STOCK_IMAGES" not in os.environ, reason="STOCK_IMAGES must point to OnePlus's images")
def test_real_firmware_cut_short():
    whole = (rf.pathlib.Path(os.environ["STOCK_IMAGES"]) / "xbl_config.img").read_bytes()
    assert read_phone.rollback_index(whole) == 0
    for size in (20, 60, 100, 5000):
        assert read_phone.rollback_index(whole[:size]) is None


@pytest.mark.parametrize("name,body,text", [
    ("adb", 'printf "List of devices attached\\n"', "exactly one phone"),
    ("adb", 'printf "a\\tdevice\\nb\\tdevice\\n"', "exactly one phone"),
    ("adb", 'printf "a\\tunauthorized\\n"', "exactly one phone"),
    ("su", "exit 1", "Root was not allowed"),
    ("su", 'case "$2" in id) echo "uid=0";; *) echo "prop a b";; esac', "incomplete"),
])
def test_stops_clearly(phone, name, body, text):
    (phone.tools / name).write_text(f"#!/bin/sh\n{body}\n")
    with pytest.raises(SystemExit, match=text):
        read_phone.main()
    assert not phone.out.exists()


def test_refuses_to_overwrite_or_guess(phone):
    phone.out.write_text("old")
    with pytest.raises(SystemExit, match="already exists"):
        read_phone.main()
    phone.out.unlink()
    (phone.images / "abl.img").unlink()
    with pytest.raises(SystemExit, match="Stock images missing: abl"):
        read_phone.main()
