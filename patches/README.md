# Changes to GrapheneOS

Each patch applies exactly to tag 2026121600 (`pins.txt`), and its header gives the origin, licence and reason. `device/apply.py` applies them. None has been compiled.

| Patch | Why the phone needs it |
|---|---|
| `bionic` | An audio recording library links to `libstdc++_vendor.so` |
| `build/soong` 1 | OnePlus and Qualcomm classes in the boot classpath are otherwise refused |
| `build/soong` 2 | Taken from the corvette port, which needed it on this tag. Not confirmed for this phone |
| `frameworks/native` 1 | The video calling library imports a constructor GrapheneOS no longer has |
| `frameworks/native` 2 | A Qualcomm connectivity library may not link to `libandroid_runtime_lazy` otherwise |
| `hardware/qcom/wlan` | Selects this phone's Wi-Fi library |
| `prebuilts/misc` | Two module names clash with 64-bit copies in `hardware/lineage/compat` |
| `system/core` | Charging may not be shown when the charger driver loads late |

The ad blocklist is also added to `system/core/rootdir/etc/hosts`, by `hosts/generate.py`.

## Considered and left out

| Candidate | Reason |
|---|---|
| Lineage `system/core` 8cf1dda9 (region at init) | Not needed for one model. See below |
| Lineage `frameworks/native` 4db58408 and 633fb51c (fingerprint overlay flags) | Nothing in this phone's display code uses them, and its sensor is believed to be ultrasonic |
| Corvette's recovery update fallback | Only matters without room for a snapshot. It changes how updates are checked, and cannot be tested yet |
| Corvette's `bootimg.go` and `filesystem_creator.go` | Only used by Soong-only builds. Do not build with `SOONG_ONLY=true` |
| Corvette's Bluetooth, camera, brightness, slider and battery current changes | Specific to that phone |

## How the phone identifies as the EU model

LineageOS builds one system for several regions. At start, its patched `init` reads the region number from the bootloader, sets `ro.boot.hardware.revision` to a name such as `EU`, and that name selects a properties file. Without the patch the name is never set, so no regional file would load.

This build supports only the EU model, so it names the file directly:

1. `odm/etc/build.prop` imports `/odm/etc/${ro.boot.prjname}/build.default.prop`. The bootloader supplies `prjname`, which should be `24863` on this phone, the only project folder in its stock firmware.
2. That file imports `build.EU.prop`, a fixed name. The change is in `device/patches/device/oneplus/infiniti/0002-own-product.patch`.
3. `build.EU.prop` sets the model `CPH2747`, the name `CPH2747EEA`, the region `EUEX` and the matching attestation names.

The files for India, North America, other regions and the Chinese model are removed. `infiniti.mk` also sets the model to `CPH2747`. On another region's phone this build would still claim to be the EU model, so it must not be installed there. If `prjname` were missing or different, the EU, NFC, Widevine and eSIM settings would not load either. Check it on the first start.
