import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("lint_overlays", ROOT / "device/lint_overlays.py")
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)

WIFI = "packages/modules/Wifi/service/ServiceWifiResources/res/values/"
WIFI_OVERLAY = "device/oneplus/infiniti/overlay/Wifi/"
CARRIER_OVERLAY = "hardware/oplus/overlay/qssi/Carrier/"
MANIFEST = """<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="x">
<overlay android:targetPackage="{}" android:targetName="{}" android:isStatic="true"/></manifest>"""
KEYS = """public class CarrierConfigManager {
 public static final String KEY_VOLTE_BOOL =
     "volte_bool";
 public static final String KEY_CAUSES_INT_ARRAY = "causes_int_array";
 public static final class Gps { public static final String KEY_PREFIX = "gps.";
 public static final String KEY_APPS_STRING = KEY_PREFIX + "apps"; }
 static { sDefaults.putBoolean(KEY_VOLTE_BOOL, false); sDefaults.putIntArray(KEY_CAUSES_INT_ARRAY, null);
 defaults.putString(KEY_APPS_STRING, ""); }
"""
FILES = {
    "frameworks/base/core/res/res/values/config.xml": "<resources><string name='config_ims_x_package'/><bool name='shared'>true</bool></resources>",
    WIFI + "config.xml": "<resources><bool name='fast'>false</bool><integer-array name='levels'/><bool name='private'>false</bool>"
                         "<integer name='odd'>1</integer></resources>",
    WIFI + "overlayable.xml": "<resources><overlayable name='WifiCustomization'><policy type='product|vendor'>"
                              "<item type='bool' name='fast'/><item type='array' name='levels'/></policy></overlayable>"
                              "<overlayable name='Other'><policy type='product'><item type='integer' name='odd'/></policy></overlayable></resources>",
    WIFI_OVERLAY + "AndroidManifest.xml": MANIFEST.format("com.android.wifi.resources", "WifiCustomization"),
    WIFI_OVERLAY + "Android.bp": 'runtime_resource_overlay {\n    name: "Wifi",\n    product_specific: true,\n}\n',
    WIFI_OVERLAY + "res/values/config.xml": "<resources><bool name='fast'>@android:bool/shared</bool>"
                                            "<integer-array name='levels'><item>1</item></integer-array></resources>",
    "packages/services/Telephony/res/values/config.xml": "<resources><string name='config_ims_x_package'/></resources>",
    "device/oneplus/infiniti/overlay/Phone/AndroidManifest.xml": MANIFEST.format("com.android.phone", ""),
    "device/oneplus/infiniti/overlay/Phone/Android.bp": 'runtime_resource_overlay {\n    name: "Phone",\n    vendor: true,\n}\n',
    "device/oneplus/infiniti/overlay/Phone/res/values/config.xml":
        "<resources><string name='config_ims_x_package'>org.codeaurora.ims</string></resources>",
    "device/oneplus/infiniti/device.mk": "PRODUCT_PACKAGES += \\\n    Wifi \\\n    Phone\n",
    "vendor/oneplus/infiniti/infiniti-vendor.mk": "PRODUCT_PACKAGES += \\\n    ims\n",
    "hardware/oplus/overlay/qssi/qssi.mk": "PRODUCT_PACKAGES += Carrier\n",
    CARRIER_OVERLAY + "AndroidManifest.xml": MANIFEST.format("com.android.carrierconfig", ""),
    CARRIER_OVERLAY + "Android.bp": 'runtime_resource_overlay {\n    name: "Carrier",\n    product_specific: true,\n}\n',
    CARRIER_OVERLAY + "res/xml/vendor.xml":
        "<carrier_config_list><carrier_config mcc='234'><boolean name='volte_bool' value='true'/>"
        "<int-array name='causes_int_array' num='1'><item value='1'/></int-array><string name='gps.apps'>a</string>"
        "<boolean name='qualcomm_only' value='true'/></carrier_config></carrier_config_list>",
    "packages/apps/CarrierConfig/res/xml/vendor.xml": "<carrier_config_list/>",
    o.CARRIER_PARSER: 'switch (attribute) { case "mcc": case "mnc": }',
    o.CARRIER_KEYS: KEYS,
}


@pytest.fixture
def tree(tmp_path):
    for name, text in FILES.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


def change(tree, name, old, new):
    text = (tree / name).read_text()
    assert old in text
    (tree / name).write_text(text.replace(old, new, 1))


def test_good_tree_passes_and_lists_unknown_settings(tree):
    assert o.lint(tree) == ([], {"qualcomm_only"})


def test_reads_names_built_from_a_prefix():
    assert o.carrier_keys(KEYS) == {"volte_bool": "boolean", "causes_int_array": "int-array", "gps.apps": "string"}


@pytest.mark.parametrize("name,old,new,message", [
    (WIFI_OVERLAY + "res/values/config.xml", "'fast'", "'gone'", "bool/gone is not in com.android.wifi.resources"),
    (WIFI_OVERLAY + "res/values/config.xml", "<integer-array name='levels'><item>1</item></integer-array>",
     "<integer name='levels'>1</integer>", "integer/levels is not in com.android.wifi.resources, which has array/levels"),
    (WIFI_OVERLAY + "res/values/config.xml", "'fast'", "'private'", "bool/private may not be overlaid"),
    (WIFI_OVERLAY + "res/values/config.xml", "</resources>", "<integer name='odd'>2</integer></resources>",
     "integer/odd belongs to Other, not WifiCustomization"),
    (WIFI_OVERLAY + "AndroidManifest.xml", "WifiCustomization", "", "belongs to WifiCustomization, not an unnamed group"),
    (WIFI_OVERLAY + "Android.bp", "product_specific", "device_specific", "bool/fast may not be overlaid from odm"),
    (WIFI_OVERLAY + "res/values/config.xml", "bool/shared", "bool/lost", "refers to missing bool/lost"),
    (WIFI_OVERLAY + "AndroidManifest.xml", "com.android.wifi.resources", "com.unknown", "unknown target com.unknown"),
    ("vendor/oneplus/infiniti/infiniti-vendor.mk", "    ims\n", "    other\n", "org.codeaurora.ims, which is not installed"),
    ("device/oneplus/infiniti/overlay/Phone/res/values/config.xml", "org.codeaurora.ims", "vendor.qti.imsrcs", "vendor.qti.imsrcs, which is not"),
    (CARRIER_OVERLAY + "res/xml/vendor.xml", "mcc='234'", "iccid='1'", "filter iccid is not supported"),
    (CARRIER_OVERLAY + "res/xml/vendor.xml", "<boolean name='volte_bool'", "<int name='volte_bool'", "volte_bool is int, Android expects boolean"),
    (CARRIER_OVERLAY + "res/xml/vendor.xml", "num='1'", "num='2'", "causes_int_array has the wrong item count"),
])
def test_broken_input_is_caught(tree, name, old, new, message):
    if "<boolean name='volte_bool'" == old:
        change(tree, name, "<boolean name='volte_bool' value='true'/>", "<int name='volte_bool' value='1'/>")
    else:
        change(tree, name, old, new)
    problems = o.lint(tree)[0]
    assert any(message in p for p in problems), problems


def test_overlay_that_is_not_installed_is_skipped(tree):
    change(tree, WIFI_OVERLAY + "res/values/config.xml", "'fast'", "'gone'")
    change(tree, "device/oneplus/infiniti/device.mk", "    Wifi \\\n", "")
    assert o.lint(tree)[0] == []


def test_missing_app_source_is_reported(tree):
    (tree / WIFI / "config.xml").unlink()
    (tree / WIFI / "overlayable.xml").unlink()
    (tree / WIFI).rmdir()
    (tree / WIFI).parent.rmdir()
    assert "ServiceWifiResources/res is missing" in o.lint(tree)[0][0]


def test_empty_tree_fails(tmp_path):
    assert o.lint(tmp_path)[0] == ["no overlays found"]


needs_tree = pytest.mark.skipif(not os.environ.get("PORT_TREE"), reason="PORT_TREE must point to a source tree after apply.py")


@needs_tree
def test_real_overlays():
    problems, unknown = o.lint(Path(os.environ["PORT_TREE"]).resolve())
    assert problems == [] and "carrier_volte_available_bool" not in unknown


@needs_tree
def test_real_targets_were_read():
    """An empty folder would make missing resources look like a fault, but an empty list of rules would hide one."""
    top = Path(os.environ["PORT_TREE"])
    for package in ("com.android.nfc", "com.android.wifi.resources", "com.android.networkstack.tethering"):
        assert o.overlayables([top / d for d in o.TARGETS[package]])
    keys = o.carrier_keys((top / o.CARRIER_KEYS).read_text())
    assert keys["carrier_volte_available_bool"] == "boolean" and keys["gps.nfw_proxy_apps"] == "string"
