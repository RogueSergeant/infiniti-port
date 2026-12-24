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
- **Kept:** the anti-rollback check during updates (see below), charging, thermal, power, modem, fingerprint and OnePlus's eSIM switch service, which controls the second SIM slot.
- **eSIM is not supported**, and an installed eSIM will stop working. See below.
- **Location:** satellite assistance data will not download, so a first fix may be slow.
- **Remote key provisioning** uses GrapheneOS's server.

## Anti-rollback check during updates

The phone may refuse to start firmware with a lower anti-rollback number than it has already used. Updates from this build carry no firmware, so the other slot could still hold old firmware. LineageOS's `xbl_config_arb_check` runs from the new odm during every update and compares the number in `xbl_config_a` and `xbl_config_b`. If the target slot's number is lower, the update stops before switching slot. The step is mandatory (`POSTINSTALL_OPTIONAL_odm=false`).

An earlier version of our patch removed this step by mistake, treating it as part of the firmware.

- **It needs our SELinux rule.** If the tool cannot open the partitions it reports success. LineageOS keeps the rule in a repository we do not use, so `sepolicy/vendor/postinstall.te` adds it.
- **Check the first update.** The update log must show `arb_current` and `arb_target`. If it says `cannot be read, assuming everything is ok`, the check is not working.
- **Limits:** it covers only `xbl_config` and only updates. It does not run when images are flashed with fastboot.
- The tool's logic, repeated in Python, reads the stock EU 17.0.2.301 image correctly. Its number there is 0.

## Safety and security parts removed

These are the ones found by reading every removal in `device/patches` and `device/remove.txt`. `tests/test_device_apply.py` also fails if a removal looks related to safety and is not named here.

| Removed | Reason and effect |
|---|---|
| `--flags 3` and `testkey_rsa4096` | They turned verified boot off or let anyone sign. Safer without them |
| `radio` firmware and `BoardConfigVendor.mk` | Updates must not write firmware |
| `TARGET_OTA_ASSERT_DEVICE` | Only LineageOS's build reads it. The update still names the device `infiniti`, but nothing tells one region's phone from another's |
| `init_oplus.cpp` (region detection) | Needs LineageOS's `init`. The build always claims to be the EU model, so do not install it on another region's phone |
| `KmSetDeviceIds` | Writes the serial number and IMEIs into the secure hardware if none are stored. That may be permanent. Without it, apps cannot get hardware proof of those identifiers if OnePlus's own are missing |
| `SYS_ADMIN` and `SYS_NICE` for Weaver and StrongBox | Copied from the corvette port. The SELinux policy grants neither service these powers, so they could not have used them. Screen lock setup must still be tested |
| `android.hardware.weaver-service.nxp` | Replaced by `android.hardware.weaver2-service.nxp`, the matching module in Android's own `hardware/nxp/weaver` |
| `vendor.lineage.health-service.default` and `charging_control` | LineageOS's charge limit, which needs its own settings. Charging and heat protection do not use it. Whether GrapheneOS's charge limit works is not known |
| `vendor.lineage.powershare-service.oplus` | Reverse charging cannot be turned on |
| `"charger.recovery"` override | **Not justified yet.** Copied from the corvette port, which does not explain it. Recovery now gets Android's own charger program as well as Qualcomm's health service |
| `system_dlkm` blocklist copy (`modules.systemdlkm_blocklist`) | Now comes from our kernel folder |
| `hardware/qcom-caf/thermal` namespace lines | Moved to `common.mk`, not lost. The thermal HAL is still installed |
| `config_persistentDataPackageName` | Gave Google Play services access to the factory reset protection data. GrapheneOS leaves it empty |
| Face unlock, `IFAAService` and `fingerprintpay` | Weaker or unwanted ways to unlock and pay |
| Trusted UI (`libtrustedapploader`, `libsi`) and `vendor_vm-system_mountpoint` | Not wanted. No app can use its protected confirmation screen |
| `seccomp_policy` files for casting (`wfd`) | Their services are removed as well |
| `permissive` SELinux test domains | Safer without them |
| Diagnostics (`diag`, `qxdm`) and `qcc` data collection | Less access and less data sent |
| eSIM app, switch app and their SELinux rules | See below |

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

eSIM is left out of the first build. The need is travel only: adding, switching and removing eSIMs for a trip. That rules out the first option, so eSIM would be a separate later patch. **Keep the home SIM in slot 1**, because turning eSIM on disconnects the physical SIM in slot 2.

### OpenEUICC instead of Google's app

Read at commit `a281500f` (18 December 2026) against GrapheneOS 2026121600. Nothing was built or run.

| | OpenEUICC | Google's app (`EuiccGoogle`) |
|---|---|---|
| Source and licence | Open, GPL 3.0 only. Its eSIM library is LGPL 2.1, and the project artwork does not allow commercial use | Closed, copied from OnePlus's firmware |
| Maintenance | Active, mostly by one person. No official release of the system version, only of its sister app EasyEUICC (1.7.2, September 2026) | Google's, but frozen at the copied version unless replaced |
| Add, switch and delete | All in the code, including QR codes, typed codes and `lpa:` links | Yes |
| Contacts | The server named in the eSIM code. Sends the phone's IMEI by default. No Google or central discovery server found in the code | The operator's server, and Google if the carrier uses its service |
| GrapheneOS limits | None specific to it. Always on | Off by default, two permissions removed, cannot see Google Play |
| Ordinary factory reset | Does not erase eSIMs, even if asked to. Delete them by hand first | Not checked |
| Evidence on OnePlus | Forum reports of it failing to open on OnePlus 9 Pro, 11 and 13. One log shows missing permissions, which fits an ordinary install rather than a built-in app | LineageOS includes it for this phone |

- **Permissions:** it needs to change phone state, read private phone state, manage eSIMs and use the secure element. All four can go to a built-in privileged app, so it does not need the system signing key that its build file asks for.
- **With LineageOS's switch app:** still needed, because OpenEUICC cannot move OnePlus's slot 2 switch. The switch app uses Android's standard eSIM interface, which OpenEUICC provides, so the two should fit together.
- **Doubt:** each time OpenEUICC starts, it closes every extra channel on all SIM cards. The switch app or calling may be using one. Test this on the phone.
- **Duress password:** GrapheneOS erases eSIMs without using either app. With slot 2 set to the physical SIM the chip is disconnected, so stored eSIMs would probably survive.

**Recommendation (unproven):** try OpenEUICC first in the later patch, pinned and built from source, without the system signing key. Install only one of the two apps. Use Google's app only if OpenEUICC fails on the phone.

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
