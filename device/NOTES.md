# Device notes

**Unbuilt.** No part of this has been compiled or started on a phone. Everything below comes from static checks on 24 December 2026.

## Proven

- The GrapheneOS tag 2026121600 has a valid signature. The signing key file is identical at three official places.
- All 44 added repositories are pinned to full commits that exist on their named branches. None clashes with GrapheneOS's paths.
- Every patch applies exactly, without moved lines. Running `apply.sh` twice gives the same tree.
- The full SELinux policy compiles with its neverallow rules, for user and userdebug, system and recovery. No domain is permissive (`su` in userdebug aside). It was compiled as one policy with `checkpolicy` from GrapheneOS's own source.
- Each HAL in the 93 checked manifests is in a framework matrix. The one exception is fastboot, which only recovery uses.
- Every value in the 23 installed resource overlays exists in GrapheneOS with the same type, may be overlaid from where it is installed, and refers only to things that exist (`device/lint_overlays.py`).
- The product makefiles parse. Each file they copy from the device, OnePlus and Qualcomm folders exists.
- The proprietary files suit the EU phone, although LineageOS took them from the Indian release (see below).
- The update contains 16 partitions, all created by the build. A firmware partition in that list, or leftover firmware files, stops the build.

## Drafted, not proven

- Whether modules compile and link, and whether the ramdisks and images are right.
- The kernel folder. `apply.py` describes the layout it needs, and `kernel/build_full.sh` is written to produce it, but no real kernel has gone through it yet.
- All hardware: calls, Wi-Fi calling, charging, thermal limits, NFC, fingerprint, camera and audio.

## Kernel folder

| Needed | Why |
|---|---|
| `dtb/*.dtb` | Android's build joins the files in this folder into the device tree image |
| `system_dlkm.modules.blocklist` | At start, the vendor script `system_dlkm_modprobe.sh` skips the drivers it lists |
| `include/` | Qualcomm's display, audio, data and NFC code does not compile without these headers |

## What differs from LineageOS

- **Verified boot:** `--flags 3` and the public test keys are gone. `apply.py` makes a throwaway key in `out/` for the build. Signing must replace it, and the release check fails if any image still uses it (`tests/test_device_avb_key.py`).
- **Firmware:** the `radio` folder, holding all 41 partition images, is deleted with the makefiles that package it. This is a separate patch, and `device/apply.py --firmware-only SOURCE_TREE` applies it alone to plain LineageOS at the same commits. Firmware files inside vendor and odm stay (GPU, touch, camera, fingerprint). `pvmfw` is Android's own build.
- **Removed:** trusted UI, casting, face unlock, Alipay and IFAA payment, hotword, Qualcomm data collection and diagnostics, Google eSIM app, and Lineage's HALs and settings.
- **Kept:** charging, thermal, power, modem, fingerprint and OnePlus's eSIM switch service, which controls the second SIM slot.
- **eSIM is not supported**, and an installed eSIM will stop working. See below.
- **Location:** satellite assistance data will not download, so a first fix may be slow.
- **Remote key provisioning** uses GrapheneOS's server.

## SIM slots and eSIM

The second slot is shared: it connects either to the physical SIM or to the eSIM chip. OnePlus's service `vendor.oplus.hardware.esim` sets the switch at every start. These findings come from reading its code and the sources, not from a phone.

- **Physical SIMs:** both slots should work. The build is set to two SIMs and two slots, and keeps the modem software, the switch service and both SIM drivers. Installing wipes the saved switch position, and the service then chooses the physical SIM, because `ro.vendor.oplus.radio.esim.default.on` is not set.
- **An eSIM already on the phone:** the profile stays on the chip, but the chip is disconnected, so it will not work. Move that number to a physical SIM before installing.
- **Turn eSIM off in the stock settings before installing.** LineageOS's switch app also tells the modem about each change. The service only moves the switch, so the modem might otherwise still expect an eSIM.

Ways to support eSIM, none implemented:

| Option | Needs | Result |
|---|---|---|
| Keep an installed eSIM | The property above set to `1` | The active profile may work without a management app. No second physical SIM, and no way to change or remove the eSIM. The modem step is the main doubt |
| Full support | Google's closed eSIM app (`EuiccGoogle`), two feature files, two resource overlays, and LineageOS's switch app with its SELinux rules, radio interface and settings library | Adding, switching and removing eSIMs |

GrapheneOS already handles Google's app: it is off until enabled in Settings, loses two permissions and cannot see Google Play. GrapheneOS says it contacts Google only if the carrier uses a Google service. It is still a closed, privileged app. The switch app is open source, but would be signed as part of the system and can control the modem's SIM slots. GrapheneOS has no equivalent, because Pixels do not share a slot this way.

## Overlays and carrier settings

Android silently ignores an overlay value that does not fit, so `device/lint_overlays.py` applies Android's own rules to every installed overlay. It also checks that each phone service an overlay names is installed. No value failed the resource rules. These carrier and calling values are removed:

| Value | Why |
|---|---|
| `config_ims_rcs_package` = `vendor.qti.imsrcs` | This RCS messaging app is not among the files LineageOS lists, so nothing would answer |
| `gps.nfw_proxy_apps` = `com.example.android.locationattribution` | A sample name. Any app installed under it, with location permission, could switch on location requests made by the network outside Android's control |
| China Telecom entry chosen by `iccid` | Android's parser does not support that filter and skips the entry, so it never applied |

Three other values are removed:

- `config_enableWifiDisplay` and `config_wifiDisplaySupportsProtectedBuffers`, because the casting files are not installed.
- `config_multiuserMaximumUsers`, which would cut GrapheneOS's limit of 32 users to 4.

**Kept:** all other carrier values, including 4G calling and Wi-Fi calling for the UK networks LineageOS lists. Calls use `org.codeaurora.ims` and Wi-Fi calling uses `vendor.qti.iwlan`. Both are installed, and their package names were read from the EU firmware.

GrapheneOS's own `CarrierConfig2` is not used. It reads Google's carrier database, which only Pixels ship, and it would replace the app that reads these settings. Do not add it. This build uses Android's `CarrierConfig` and its public list of network access points. That list has data and calling entries for O2, EE, Vodafone and Three in the UK. Smaller networks may need settings entered by hand.

The check prints the settings GrapheneOS does not define. Those have no effect on Android itself, but Qualcomm's calling app may read them.

## Proprietary files compared with the EU firmware

`docs/file-comparison.md` covers all 2,349 files. Of these, 2,305 are identical and 39 differ only by documented fix-ups. The other five are harmless here:

- **`thermal-engine.conf`:** the stock file is an empty placeholder, because OnePlus applies its limits elsewhere. This build needs LineageOS's version, generated from OnePlus's heat settings. Running the generator on the EU firmware gives the same file.
- **`charger_cool_down.conf`:** also generated, with the same result from the EU firmware. The power HAL reads it to slow charging when the phone is warm. This build keeps that HAL.
- **`libOplusSpatializerAidl.so`:** one changed instruction, documented by LineageOS, in the spatial audio effect. It affects sound only.
- **Two "Hey Google" setup apps:** not installed in this build.

Both heat files use the case temperature, which OnePlus's `horae` service calculates. The build includes it and turns it on. Heat and charging limits must still be tested on the phone.

## First build: likely failures

1. Missing standard headers in Qualcomm code. We fixed the ones the corvette port reported and have not looked for more.
2. Kernel headers: `include/` must have Qualcomm's audio and display headers in `audio/` and `display/`.
3. A module name defined twice, or a dependency Lineage's build provided. The name scan covered the added repositories, not all of GrapheneOS.
4. Vendor library checks: symbols that a proprietary library needs and GrapheneOS lacks. Only the libraries behind our patches were examined.
5. Image assembly: vendor ramdisk contents, `system_dlkm` load list and partition sizes.

## First start: likely failures

- SELinux denials. The compile proves the rules are consistent, not that they are complete.
- NXP Weaver and StrongBox run without `SYS_ADMIN` and `SYS_NICE`. If screen lock setup fails, check these first.
- OnePlus's display service file makes a high-brightness control writable by every process, subject to SELinux.

## Repeating the checks

```
python3 manifest/verify.py tag|paths MANIFEST_CLONE
python3 manifest/verify.py commits
device/apply.sh SOURCE_TREE KERNEL_DIR
python3 device/lint_policy.py SOURCE_TREE CHECKPOLICY
python3 device/lint_vintf.py SOURCE_TREE MANIFEST.xml...
python3 device/lint_overlays.py SOURCE_TREE
PORT_NETWORK=1 PORT_TREE=SOURCE_TREE CHECKPOLICY=... pytest tests
```

Without those variables, the tests that need downloads or a source tree are skipped.
