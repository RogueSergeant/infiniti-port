"""Check that the phone's resource overlays fit GrapheneOS's resources, using Android's own rules.

Android silently skips an overlay value that breaks a rule, so the phone would keep the default.

lint_overlays.py SOURCE_TREE      (after apply.py)
"""
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ANDROID = "{http://schemas.android.com/apk/res/android}"
OVERLAYS = ("device/oneplus/*/overlay", "hardware/oplus/overlay/*")
FRAMEWORK = ("frameworks/base/core/res/res",)
SETTINGS_LIB = "frameworks/base/packages/SettingsLib/res"
TARGETS = {
    "android": FRAMEWORK,
    "com.android.systemui": tuple(f"frameworks/base/packages/SystemUI/{d}" for d in
                                  ("res", "res-keyguard", "res-product", "shared/res", "customization/res")) + (SETTINGS_LIB,),
    "com.android.settings": ("packages/apps/Settings/res", "packages/apps/Settings/res-product", SETTINGS_LIB),
    "com.android.providers.settings": ("frameworks/base/packages/SettingsProvider/res",),
    "com.android.phone": ("packages/services/Telephony/res",),
    "com.android.carrierconfig": ("packages/apps/CarrierConfig/res",),
    "com.android.se": ("packages/apps/SecureElement/res",),
    "com.android.nfc": ("packages/modules/Nfc/NfcNci/res",),
    "com.android.wifi.resources": ("packages/modules/Wifi/service/ServiceWifiResources/res",),
    "com.android.networkstack.tethering": ("packages/modules/Connectivity/Tethering/res",),
}
PARTITIONS = (("product_specific", "product"), ("device_specific", "odm"), ("system_ext_specific", "system"),
              ("vendor", "vendor"), ("soc_specific", "vendor"), ("proprietary", "vendor"))
CARRIER_KEYS = "frameworks/base/telephony/java/android/telephony/CarrierConfigManager.java"
CARRIER_PARSER = "packages/apps/CarrierConfig/src/com/android/carrierconfig/DefaultCarrierConfigService.java"
# Phone services the overlays may name, and the module that installs each. Read from the EU firmware's apps.
SERVICES = {"org.codeaurora.ims": "ims", "vendor.qti.iwlan": "IWlanService"}
KEY_TYPES = {"Boolean": "boolean", "Int": "int", "Long": "long", "String": "string", "Double": "double",
             "IntArray": "int-array", "StringArray": "string-array", "LongArray": "long-array",
             "PersistableBundle": "pbundle_as_map"}


def kind(element):
    if element.tag == "item":
        return element.get("type")
    return "array" if element.tag in ("integer-array", "string-array") else element.tag


def value_files(folder):
    return sorted(p for p in folder.glob("values*/*.xml"))


def resources(folders):
    """Every (type, name) defined under these resource folders."""
    found = set()
    for folder in folders:
        for path in value_files(folder):
            for e in ET.parse(path).getroot():
                if isinstance(e.tag, str) and e.get("name") and e.tag != "overlayable":
                    found.add((kind(e), e.get("name")))
        # The Git index also names files that a partial checkout leaves out.
        listed = subprocess.run(["git", "-C", folder, "ls-files"], capture_output=True, text=True).stdout.splitlines()
        for name in {*listed, *(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())}:
            parts = name.split("/")
            if len(parts) == 2 and not parts[0].startswith("values"):
                found.add((parts[0].split("-")[0], parts[1].split(".")[0]))
    return found


def overlayables(folders):
    """{(type, name): (overlayable name, allowed partitions)}, empty when the app declares none."""
    found = {}
    for folder in folders:
        for path in value_files(folder):
            for block in ET.parse(path).getroot().iter("overlayable"):
                for policy in block.iter("policy"):
                    for item in policy.iter("item"):
                        found[item.get("type"), item.get("name")] = (block.get("name"), policy.get("type").split("|"))
    return found


def partition(blueprint):
    for option, name in PARTITIONS:
        if re.search(rf"\b{option}: true", blueprint):
            return name
    return "system"


def installed_modules(root):
    """Names listed in the makefiles of the device, its proprietary files and the shared OnePlus overlays."""
    places = ("device/oneplus/*/*.mk", "vendor/oneplus/*/*.mk", "hardware/oplus/overlay/*/*.mk")
    text = "\n".join(p.read_text() for g in places for p in root.glob(g))
    return set(re.findall(r"[\w.-]+", re.sub(r"#.*", "", text)))


def references(folder):
    for path in value_files(folder):
        for e in ET.parse(path).getroot().iter():
            texts = [e.text or "", *e.attrib.values()] if isinstance(e.tag, str) else []
            for text in texts:
                match = re.fullmatch(r"\s*[@?]\*?(?:(\w[\w.]*):)?(\w+)/([\w.]+)\s*", text)
                if match:
                    yield path, match[1], (match[2], match[3])


def check_services(folder, installed):
    problems = []
    for path in value_files(folder / "res"):
        for e in ET.parse(path).getroot().iter("string"):
            if re.fullmatch(r"config_(ims|wlan|qualified)_?\w*_package", e.get("name")) and SERVICES.get(e.text) not in installed:
                problems.append(f"{folder.name}: {e.get('name')} names {e.text}, which is not installed")
    return problems


def check_overlay(root, folder, framework, cache):
    manifest = ET.parse(folder / "AndroidManifest.xml").getroot().find("overlay")
    package, target_name = manifest.get(ANDROID + "targetPackage"), manifest.get(ANDROID + "targetName") or ""
    if package not in TARGETS:
        return [f"{folder.name}: unknown target {package}"]
    if package not in cache:
        folders = [root / d for d in TARGETS[package]]
        if not folders[0].is_dir():
            return [f"{folder.name}: {TARGETS[package][0]} is missing"]
        cache[package] = (resources(folders), overlayables(folders))
    known, allowed = cache[package]
    place = partition((folder / "Android.bp").read_text())
    own = resources([folder / "res"])
    problems = []
    for entry in sorted(own):
        label = f"{folder.name}: {entry[0]}/{entry[1]}"
        if entry not in known:
            others = sorted(t for t, n in known if n == entry[1])
            problems.append(f"{label} is not in {package}" + (f", which has {others[0]}/{entry[1]}" if others else ""))
        elif allowed:
            name, places = allowed.get(entry, (None, ()))
            if name is None:
                problems.append(f"{label} may not be overlaid")
            elif name != target_name:
                problems.append(f"{label} belongs to {name}, not {target_name or 'an unnamed group'}")
            elif place not in places and "public" not in places:
                problems.append(f"{label} may not be overlaid from {place}")
    for path, owner, entry in references(folder / "res"):
        if owner not in (None, "android") or entry[0] == "id":
            continue
        if entry not in (framework if owner else own):
            problems.append(f"{folder.name}: {path.name} refers to missing {entry[0]}/{entry[1]}")
    return problems


def carrier_keys(source):
    """{setting name: type} from CarrierConfigManager's constants and defaults."""
    constants, prefix, scope = {}, "", ""
    for owner, key, prefixed, text in re.findall(
            r"\bclass (\w+) \{|String\s+(KEY_\w+)\s*=\s*(KEY_PREFIX\s*\+\s*)?\"([^\"]+)\"", source):
        if owner:
            scope = owner
        elif key == "KEY_PREFIX":
            prefix = text
        else:
            constants[scope, key] = (prefix if prefixed else "") + text
    names = {}
    for (scope, key), name in constants.items():
        names.setdefault(key, set()).add(name)
    types = {name: None for name in constants.values()}
    for method, owner, key in re.findall(r"\.put(\w+)\(\s*(?:(\w+)\.)?(KEY_\w+)", source):
        found = {constants[owner, key]} if (owner, key) in constants else names.get(key, set())
        if len(found) == 1:
            types[found.pop()] = KEY_TYPES.get(method, method)
    return types


def check_carrier(root, path):
    """Problems with vendor.xml, and the settings Android itself does not define."""
    keys = carrier_keys((root / CARRIER_KEYS).read_text())
    filters = set(re.findall(r'case "(\w+)":', (root / CARRIER_PARSER).read_text()))
    problems, unknown = [], set()
    for config in ET.parse(path).getroot():
        where = " ".join(f"{k}={v}" for k, v in config.attrib.items()) or "all carriers"
        problems += [f"vendor.xml: {where}: filter {k} is not supported" for k in config.attrib if k not in filters]
        for e in config:
            name = e.get("name")
            if name not in keys:
                unknown.add(name)
            elif keys[name] and keys[name] != e.tag:
                problems.append(f"vendor.xml: {where}: {name} is {e.tag}, Android expects {keys[name]}")
            if e.tag.endswith("-array") and int(e.get("num")) != len(e):
                problems.append(f"vendor.xml: {where}: {name} has the wrong item count")
    return problems, unknown


def lint(root):
    framework = resources([root / d for d in FRAMEWORK])
    installed, cache, problems, unknown = installed_modules(root), {}, [], set()
    folders = sorted(p.parent for g in OVERLAYS for p in root.glob(g + "/*/AndroidManifest.xml"))
    if not folders:
        return ["no overlays found"], unknown
    for folder in folders:
        if re.search(r'name: "([^"]+)"', (folder / "Android.bp").read_text())[1] not in installed:
            continue
        problems += check_overlay(root, folder, framework, cache) + check_services(folder, installed)
        if (folder / "res/xml/vendor.xml").exists():
            found, unknown = check_carrier(root, folder / "res/xml/vendor.xml")
            problems += found
    return problems, unknown


if __name__ == "__main__":
    found, names = lint(Path(sys.argv[1]).resolve())
    if names:
        print(f"Carrier settings only OnePlus or Qualcomm code may read: {', '.join(sorted(names))}")
    if found:
        sys.exit("\n".join(found))
    print("Overlays OK")
