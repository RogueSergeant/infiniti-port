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

## Blocklist and bank apps

`hosts/allow.txt` keeps fraud and device checks working, because blocking one can stop a sign-in or a payment. Only one is tied to the user's banks: Virgin Money's privacy notice names BioCatch, whose servers the lists block. Starling's notice names no such provider. The others are common providers, allowed as a precaution.

Braze stays blocked. It sends marketing and in-app messages, and no public source says that Starling or Virgin Money uses it or needs it for sign-in or payment alerts. The Exodus reports for Starling (4.72.1, October 2026) and both Virgin Money apps (24.6.303 from 2024, and cards 3.7.181 from June 2026) do not list it. Exodus only finds code it recognises, so this is not proof.

If a bank app misbehaves, try these in order, one at a time:

1. Add `braze.com`, `braze.eu`, `appboy.com` and `appboycdn.com` to `allow.txt`.
2. For the older Virgin Money app, add `appsflyer.com`. Exodus found its code there.
3. Add `slc.stats.paypal.com` if a PayPal payment fails. We found no public description of it.

## Kernel folder

| Needed | Why |
|---|---|
| `dtb/*.dtb` | Android's build joins the files in this folder into the device tree image |
| `system_dlkm.modules.blocklist` | At start, the vendor script `system_dlkm_modprobe.sh` skips the drivers it lists |
| `include/` | Qualcomm's display, audio, data and NFC code does not compile without these headers |

### Drivers left out

`exclude_drivers.txt` names 26 drivers that LineageOS's kernel rules build but the phone does not need, with a reason for each: four Qualcomm tests, a second build of the video driver, and 21 files from Google's KUnit tests. `apply.py` leaves them out, and stops if a driver that stays depends on one, if one is in a load list we did not expect, or if a driver cannot be read. It compares the symbols and names inside the built drivers, as `depmod` does.

- `ipclite_test` was in LineageOS's load list and its blocklist, so it never loaded. It is gone from the list. The blocklist line stays and does no harm.
- `test-kit` stays. Despite its name, OnePlus's charging driver needs it.
- Checked against the 561 drivers in the stock 17.0.2.301 `vendor_dlkm` and `system_dlkm`: nothing that stays needs one of these. The records of the first full kernel build (run 51609200248, stage C) agree, by driver and by symbol. The build repeats the check on the real files.

`apply.py` also stops if a driver needs one that is not loaded by then, or not in a partition it can load from. With the lists we use, no driver in the full build has that problem.

It checks the kernel folder's load lists, but Android uses the ones in the device tree. So `apply.py` also stops unless both hold the same names in the same order, apart from the drivers we leave out. `system_dlkm` has only one list, copied from the kernel folder.

### Drivers stock loads and we do not

The build reads LineageOS's load lists in the device tree, not the ones the kernel build makes. A normal start loads 681 different drivers on stock and 563 on ours. 555 are the same, including `msm_video`. **No charging, display, audio, modem or camera driver is missing by name.** These are counts of the load lists. A few listed drivers are also blocked, so they never load: `slc_perfmon`, `can-bcm`, `can-gw`, `can-raw`, `kheaders` and `ptp_kvm` on both, and `ipclite_test` and `oplus_data_record` on stock. This compares names and the hardware listed in stock's device tree. It does not show that our versions work.

| Stock only (126) | What we know |
|---|---|
| `atmel_mxt_ts`, `goodix_ts`, `st_fts`, `qts` | Touch drivers for other hardware or trusted touch. The `oplus_bsp_tp_*` and `oplus_bsp_synaptics_tcm2` touch drivers are the same as stock |
| `qbt_handler`, `gpi` | No matching hardware found. Fingerprint uses `oplus_bsp_uff_fp_driver`, and `msm_gpi` does `gpi`'s job. Both load on stock and ours |
| `ntc_switch`, `oplus_fan` | **Heat:** they switch temperature sensors and run a fan. None of the 16 hardware variants in stock's `dtbo` has either |
| `cpufreq_bouncing` | **Heat:** OnePlus's extra control of how long the processor stays at top speed. The other heat drivers are the same. Watch the temperature under long loads |
| `mem-offline` | Turns off unused memory to save power |
| `ipclite_test` | A test we leave out. It is on stock's load list, but stock's blocklist stops it loading. It is also on the kernel folder's list, so a comparison with that list will name it |
| `oplus_bsp_dfr_pmic_watchdog` and other `oplus_bsp_dfr_*`, `storage_log`, `mtk_wdt` | Crash reports, logs and restarting after a freeze. The phone may need a long press of the power button if it hangs |
| `oplus_bsp_zram_opt`, `oplus_bsp_mglru_opt`, `oplus_bsp_sched_*`, `oplus_bsp_geas_*`, `iolimit_pid` and similar | Speed tuning for memory, storage and apps |
| `oplus_network_*`, `oplus_wifi*`, `oplus_connectivity_*` | Network tuning, and satellite messaging |
| `oplus_icc_mcu` | **Unknown.** A small chip on this phone that OnePlus keeps with its network drivers. LineageOS lists the chip but does not build the driver |
| `leds-qcom-lpg` | Red, green and blue light controller. The device tree describes one, but we do not know if the phone has a visible light. If it does, it will not work |
| `stm_nfc_i2c`, `stm_st54se_gpio` | NFC and secure chip from ST. This phone's files are for NXP |
| `inte`, `oplus_secure_guard_new` | OnePlus's own checks for a changed system |
| The rest | OnePlus additions with no sign of hardware we need |

- **Later start:** `bcl_soc`, which helps limit battery current, loads from `vendor_dlkm`. Stock loads it a little earlier, from the startup image.
- **Ours only:** eight Google drivers from `system_dlkm`, such as `efivarfs` and `pstore_blk`. Google's list loads them and OnePlus's does not.
- **In no load list:** 51 more drivers ship in `vendor_dlkm`, as LineageOS does. Two are needed by listed drivers: `wcd937x_dlkm` (audio) and `qcom-spmi-wled` (camera).

**At the first start,** compare the loaded drivers (`/proc/modules`) with stock's list and the table above. Explain anything else that is missing. Also check the log for `oplus_icc_mcu` or its chip, `icc_mcu_dev`, and watch the temperature under a long load, because `cpufreq_bouncing` is absent.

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

- **It stops when unsure.** LineageOS's tool reports success if it cannot open the partitions, and reads past the end of a damaged image. `hardware/qcom-caf/common/0002-anti-rollback-fail-closed.patch` makes anything but a certain answer stop the update and log the cause.
- **It needs our SELinux rule.** LineageOS keeps the rule in a repository we do not use, so `sepolicy/vendor/postinstall.te` adds it. Without the rule, every update would now stop.
- **Limits:** it covers only `xbl_config` and only updates. It does not run when images are flashed with fastboot.
- **Tested on a computer:** the patched source, compiled with stand-ins for Android's logging and file functions, on made-up images and the stock EU 17.0.2.301 image, whose number is 0. It has not been compiled for Android.

What to look for in the update log (`logcat -s update_engine`, or "View recovery logs" in recovery). The lines follow `Subprocess output:`.

| Line | Meaning |
|---|---|
| `arb_current: 0, arb_target: 0, target_slot: 1` then `anti-rollback check passed` | It worked. The numbers and the slot can differ. Slot 0 is A, and 1 is B |
| `update stopped: the firmware in the target slot is older than the current one` | Do not force it. The other slot needs matching firmware first |
| `update stopped: cannot open or read` ... `Permission denied` | Our SELinux rule is not working |
| `update stopped:` ... `is truncated`, `is not a 64-bit ELF image` or `has no signature header this tool knows` | That slot's `xbl_config` is damaged, empty or in a new format |
| None of these | The check did not run. Do not restart into the update |

A stopped update shows as error 5 (`kPostinstallRunnerError`).

**Installing from recovery.** The check runs there too, and comes from the package being installed, not from the recovery. Recovery counts as an update engine in the SELinux policy, mounts the new odm as `postinstall_file` and so starts the tool as `postinstall`, as the running system does. The three system policy files that decide this are identical in LineageOS and GrapheneOS. Our own recovery contains our rule. A LineageOS recovery has LineageOS's identical rule. This comes from reading the sources and compiling our policy, not from a phone.

**On the first install, a stopped update does not leave a working phone.** By then the starting files have been replaced, so OxygenOS will probably not start. The slot is not switched, and recovery still works. Use "The way back" in `docs/install-day.md`. Confirm that both slots hold 17.0.2.301 beforehand, and this should not happen.

## Safety and security parts removed

These are the ones found by reading every removal in `device/patches` and `device/remove.txt`. `tests/test_device_apply.py` also fails if a removal looks related to safety and is not named here.

| Removed | Reason and effect |
|---|---|
| `--flags 3` and `testkey_rsa4096` | They turned verified boot off or let anyone sign. Safer without them |
| `radio` firmware and `BoardConfigVendor.mk` | Updates must not write firmware |
| `TARGET_OTA_ASSERT_DEVICE` | Only LineageOS's build reads it. The update still names the device `infiniti`, but nothing tells one region's phone from another's |
| `init_oplus.cpp` (region detection) | Needs LineageOS's `init`. The build always claims to be the EU model, so do not install it on another region's phone |
| `KmSetDeviceIds` | Writes the serial number and IMEIs into the secure hardware if none are stored. That may be permanent. Without it, apps cannot get hardware proof of those identifiers if OnePlus's own are missing |
| `android.hardware.weaver-service.nxp` | Replaced by `android.hardware.weaver2-service.nxp`, the matching module in Android's own `hardware/nxp/weaver` |
| `vendor.lineage.health-service.default` and `charging_control` | LineageOS's charge limit, which needs its own settings. Charging and heat protection do not use it. Whether GrapheneOS's charge limit works is not known |
| `vendor.lineage.powershare-service.oplus` | Reverse charging cannot be turned on |
| `system_dlkm` blocklist copy (`modules.systemdlkm_blocklist`) | Now comes from our kernel folder |
| `hardware/qcom-caf/thermal` namespace lines | Moved to `common.mk`, not lost. The thermal HAL is still installed |
| `config_persistentDataPackageName` | Gave Google Play services access to the factory reset protection data. GrapheneOS leaves it empty |
| Face unlock, `IFAAService` and `fingerprintpay` | Weaker or unwanted ways to unlock and pay |
| Trusted UI (`libtrustedapploader`, `libsi`) and `vendor_vm-system_mountpoint` | Not wanted. No app can use its protected confirmation screen |
| `seccomp_policy` files for casting (`wfd`) | Their services are removed as well |
| `permissive` SELinux test domains | Safer without them |
| Diagnostics (`diag`, `qxdm`) and `qcc` data collection | Less access and less data sent |
| eSIM app, switch app and their SELinux rules | See below |

## Changes copied from the corvette port

Each was checked against this phone's sources. Two had no good reason and are back to LineageOS's version: the `charger.recovery` override, and the `SYS_ADMIN` and `SYS_NICE` powers for Weaver and StrongBox.

| Change | Why it is needed here |
|---|---|
| Full directory names in `fsgen` | We copy a file to `vendor/firmware_mnt`, which the original takes for `vendor/firmware`. This code runs in every build |
| `BOARD_USES_FULL_RECOVERY_IMAGE` | Otherwise the build also makes a patch that rebuilds recovery from boot, for phones without A/B updates |
| First-stage `fstab.qcom` copied by the makefile | The module type it used is restricted in Android's build. LineageOS lifts that |
| Mount folders made with a small file | They used LineageOS's `mkdir` module type |
| Display options in headers | `export_cflags` exists only in LineageOS's build |
| Empty `libPeripheralStateUtils` removed, with the two links to it | It has the same name as OnePlus's library, which the audio code loads by name when it runs |
| Wi-Fi library selection, namespaces and `wpa_supplicant` calls | GrapheneOS lists only Pixel chips, does not let these files change product settings, and has newer function signatures |
| `mac_privacy_logging` | Hides MAC addresses in logs |
| Standard headers | The files use `std::mutex`, `std::thread` or similar without including them |

## Module visibility

LineageOS's build lets every folder use modules from every other exported folder. GrapheneOS's does not. `device/lint_modules.py SOURCE_TREE` finds modules that need something out of sight, and properties only LineageOS's build knows. It found two mistakes that would have stopped the build, both in the audio library: a link to a stub we had removed, and `export_cflags`. OnePlus's eight audio options are now in `PalDefs.h`. They set the layout of objects shared with its libraries, so a test compares them with `common.mk`.

The check reads text and does not replace the real build.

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

1. Missing standard headers in Qualcomm code. We copied the fixes from the corvette port and have not looked for more.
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
