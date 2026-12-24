"""Read what we still need to know from the phone, in one go. It only reads: nothing on the phone is changed.

read_phone.py STOCK_IMAGES_DIR NEW_OUTPUT_FILE

Needs OxygenOS running, USB debugging on, and root allowed for the shell. The output leaves out the serial number.
It fails if it is not safe to start the first install.
"""
import base64
import hashlib
import json
import pathlib
import re
import struct
import subprocess
import sys

import check_ota

BASELINE = json.loads((pathlib.Path(__file__).resolve().parent / "stock_baseline.json").read_text())
FIRMWARE = [n for n in BASELINE["firmware_partitions"] if not n.startswith("my_")]
BOOT = ["boot", "dtbo", "init_boot", "pvmfw", "recovery", "vbmeta", "vbmeta_system", "vbmeta_vendor", "vendor_boot"]
PROPERTIES = ["ro.product.model", "ro.build.display.id", "ro.build.date.utc", "ro.build.version.security_patch",
              "ro.boot.slot_suffix", "ro.virtual_ab.enabled", "ro.boot.hypervisor.vm.supported",
              "ro.boot.hypervisor.protected_vm.supported"]


MODEL = "CPH2747"
# OxygenOS has no bootctl to ask, so read what it would read: a 64-byte note in misc, and the updater's own file. The updater
# marks an update that is still being written, which the note leaves out. Names and numbers are from Android 17's source.
MISC_NOTE, MISC_MAGIC = 32768, 0x56740AB0
MISC_STATES = {0: "none", 2: "snapshotted", 3: "merging", 4: "cancelled"}
UPDATER_STATES = {1: "initiated", 2: "unverified", 3: "merging", 4: "merge-needs-reboot", 5: "merge-completed",
                  6: "merge-failed", 7: "cancelled"}


def phone_script(blocks="/dev/block/by-name", state="/metadata/ota/state"):
    """Every command here only reads."""
    lines = [f'echo "prop {name} $(getprop {name})"' for name in PROPERTIES]
    for slot in (0, 1):
        for what in ("is-slot-bootable", "is-slot-marked-successful"):
            lines.append(f'bootctl {what} {slot} >/dev/null 2>&1; echo "slot {slot} {what} exit $?"')
    lines.append(f'echo "update misc $(tail -c +{MISC_NOTE + 1} {blocks}/misc 2>/dev/null | head -c 64 | base64 | tr -d "\\n")"')
    # The full stop shows that the file was read, because after a finished update it is empty.
    lines.append(f'echo "update updater $({{ base64 < {state} && echo .; }} 2>/dev/null | tr -d "\\n")"')
    for name in BOOT + FIRMWARE:
        size = BASELINE["stock_image_sizes"][name]
        for slot in "ab":
            path = f"{blocks}/{name}_{slot}"
            lines.append(f'echo "part {name}_{slot} $(blockdev --getsize64 {path} 2>/dev/null || echo none)'
                         f' $(head -c {size} {path} 2>/dev/null | sha256sum | cut -d" " -f1)"')
    for name in ("xbl", "uefi", "tz", "aop"):
        for slot in "ab":
            lines.append(f'echo "version {name}_{slot} $(grep -aoE "QC_IMAGE_VERSION_STRING=[A-Za-z0-9._-]+" {blocks}/{name}_{slot}'
                         ' 2>/dev/null | head -n 1)"')
    for slot in "ab":
        lines.append(f'echo "xblconfig {slot} $(head -c {BASELINE["stock_image_sizes"]["xbl_config"]} {blocks}/xbl_config_{slot}'
                     ' 2>/dev/null | base64 | tr -d "\\n")"')
    # Does a saved OxygenOS package allow installing from a file?
    lines.append('find /storage/emulated/0 -maxdepth 2 -name "*.zip" -size +5G 2>/dev/null | while read -r file; do '
                 'unzip -p "$file" META-INF/com/android/metadata 2>/dev/null </dev/null | grep -E "^(version_name|forbid_ota)" | '
                 'while read -r line; do echo "package $line"; done; done')
    lines += ['lpdump --slot=0 2>/dev/null | grep -E "^ *(Name|Group|Maximum size|Metadata version|Size):" | cut -c1-100 | '
              'while read -r line; do echo "super $line"; done', 'echo "end"']
    return "\n".join(lines)


def rollback_index(data):
    """Anti-rollback number that Qualcomm firmware carries in its signed hash segment. None if it cannot be read."""
    try:
        return find_rollback_index(data)
    except (struct.error, OverflowError):
        return None


def find_rollback_index(data):
    if data[:5] != b"\x7fELF\x02":
        return None
    start, count = struct.unpack_from("<Q", data, 32)[0], struct.unpack_from("<H", data, 56)[0]
    for i in range(count):
        flags, offset = struct.unpack_from("<IQ", data, start + 56 * i + 4)
        if flags >> 24 & 7 == 2:
            header = struct.unpack_from("<10I", data, offset)
            if header[1] != 7 or not header[4]:
                return None
            return struct.unpack_from("<3I", data, offset + 40 + header[2])[2]
    return None


def misc_state(data):
    if len(data) != 64:
        return "unknown"
    version, magic, status = struct.unpack_from("<BIB", data)
    return MISC_STATES.get(status, "unknown") if (version, magic) == (2, MISC_MAGIC) else "unknown"


def updater_state(data):
    # Only what the updater itself writes counts as finished. Some of its old words also parse as a message without a state.
    if data in (b"", b"none", b"\x08\x00"):
        return "none"
    try:
        return UPDATER_STATES.get(check_ota.fields(data)[1][-1], "unknown")
    except (ValueError, KeyError, IndexError, TypeError):
        return "unknown"


def summary(text, images):
    images, rows = pathlib.Path(images), [line.split(" ", 2) for line in text.splitlines()]
    if not rows or rows[-1] != ["end"]:
        raise ValueError("the phone's answer is incomplete")
    result = {"properties": {}, "slots": {}, "sizes": {}, "matches_17.0.2.301": {"a": [], "b": []},
              "differs_from_17.0.2.301": {"a": [], "b": []}, "not_read": [], "versions": {}, "rollback_index": {}, "update": {"misc": "unknown", "updater": "unknown"}, "saved_package": [], "super": []}
    empty = hashlib.sha256(b"").hexdigest()
    for kind, name, *rest in (r for r in rows if len(r) > 1):
        value = rest[0] if rest else ""
        if kind == "prop":
            result["properties"][name] = value
        elif kind == "slot":
            what, _, code = value.split()
            result["slots"].setdefault("ab"[int(name)], {})[what] = {"0": "yes", "1": "no"}.get(code, "unknown")
        elif kind == "update" and name == "misc":
            result["update"][name] = misc_state(base64.b64decode(value))
        elif kind == "update" and value.endswith("."):
            result["update"][name] = updater_state(base64.b64decode(value[:-1]))
        elif kind == "part":
            size, _, digest = value.partition(" ")
            base, slot = name.rsplit("_", 1)
            if not size.isdigit() or digest in ("", empty):
                result["not_read"].append(name)
                continue
            result["sizes"][name] = int(size)
            stock = hashlib.sha256((images / f"{base}.img").read_bytes()).hexdigest()
            result["matches_17.0.2.301" if digest == stock else "differs_from_17.0.2.301"][slot].append(base)
        elif kind == "version":
            result["versions"][name] = value.partition("=")[2] or "unknown"
        elif kind == "xblconfig":
            index = rollback_index(base64.b64decode(value))
            result["rollback_index"][name] = "unknown" if index is None else index
        elif kind in ("super", "package"):
            result["super" if kind == "super" else "saved_package"].append(" ".join([name, value]).strip())
    return result


def first_install_problems(result):
    """The install goes to the slot not in use. Both slots must hold 17.0.2.301, and the target must not be older."""
    problems = [f"{name} could not be read" for name in result["not_read"]]
    model = result["properties"].get("ro.product.model")
    if model != MODEL:
        problems.append(f"this phone is {model or 'an unknown model'}, not {MODEL}")
    if set(result["update"].values()) != {"none"}:
        found = ", ".join(f"{k}: {v}" for k, v in result["update"].items())
        problems.append(f"an update is unfinished, or its state could not be read ({found})")
    for slot in "ab":
        known = [*result["matches_17.0.2.301"][slot], *(n.rsplit("_", 1)[0] for n in result["not_read"] if n.endswith(f"_{slot}"))]
        problems += [f"slot {slot}: {name} is not 17.0.2.301" for name in FIRMWARE if name not in known]
        if not isinstance(result["rollback_index"].get(slot), int):
            problems.append(f"slot {slot}: downgrade number could not be read")
    current = result["properties"].get("ro.boot.slot_suffix", "").lstrip("_")
    if current not in ("a", "b"):
        problems.append("the slot in use could not be read")
    elif all(isinstance(result["rollback_index"].get(s), int) for s in "ab"):
        target = "b" if current == "a" else "a"
        if result["rollback_index"][target] < result["rollback_index"][current]:
            problems.append(f"slot {target}, where the install goes, has older firmware than slot {current}")
    return problems


def main():
    images, output = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
    if output.exists():
        sys.exit(f"{output} already exists")
    missing = [n for n in BOOT + FIRMWARE if not (images / f"{n}.img").is_file()]
    if missing:
        sys.exit("Stock images missing: " + ", ".join(missing))
    listed = subprocess.run(["adb", "devices"], capture_output=True, text=True, check=True).stdout
    if len(re.findall(r"\tdevice$", listed, re.M)) != 1:
        sys.exit("Connect exactly one phone, with USB debugging allowed")
    if subprocess.run(["adb", "exec-out", "su -c id"], capture_output=True, text=True).stdout.find("uid=0") < 0:
        sys.exit("Root was not allowed for the shell")
    # su runs a shell that takes the read-only script from standard input, so nothing is copied to the phone.
    answer = subprocess.run(["adb", "shell", "-T", "su -c sh"], input=phone_script(), capture_output=True, text=True)
    try:
        result = summary(answer.stdout.replace("\r", ""), images)
    except ValueError as error:
        sys.exit(str(error))
    output.write_text(json.dumps(result, indent=1) + "\n")
    for slot in "ab":
        old = [n for n in result["differs_from_17.0.2.301"][slot] if n in FIRMWARE]
        same = [n for n in result["matches_17.0.2.301"][slot] if n in FIRMWARE]
        print(f"Slot {slot}: {len(same)} of {len(FIRMWARE)} firmware partitions are 17.0.2.301, {len(old)} differ, "
              f"rollback index {result['rollback_index'].get(slot, 'unknown')}")
    print(f"Saved to {output}")
    problems = first_install_problems(result)
    if problems:
        sys.exit("\n".join(["Do not start the first install:", *problems]))
    print("Slot check passed: both slots hold 17.0.2.301, and the slot we install to is not older")


if __name__ == "__main__":
    main()
