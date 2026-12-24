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
| Lineage `system/core` 8cf1dda9 (region at init) | Only the EU model is supported, so its properties are imported directly |
| Lineage `frameworks/native` 4db58408 and 633fb51c (fingerprint overlay flags) | Nothing in this phone's display code uses them, and its sensor is believed to be ultrasonic |
| Corvette's recovery update fallback | Only matters without room for a snapshot. It changes how updates are checked, and cannot be tested yet |
| Corvette's `bootimg.go` and `filesystem_creator.go` | Only used by Soong-only builds. Do not build with `SOONG_ONLY=true` |
| Corvette's Bluetooth, camera, brightness, slider and battery current changes | Specific to that phone |
