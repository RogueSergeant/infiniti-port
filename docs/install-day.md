# Install day, and the way back

> **Nothing on this page has been tried on this phone.** Every marked step needs your separate approval on the day.
>
> 📱 = touches the phone. 🧨 = wipes the phone's data.

## Never do these

- Never lock the bootloader. With a custom system it may permanently brick the phone.
- Never write to `abl`, `xbl` (or anything starting `xbl`), `efisp`, `persist`, or the modem calibration partitions (`modemst1`, `modemst2`, `fsg`, `fsc`).
- Never install older firmware, or firmware for another model or region.
- Never turn off verification flags on `vbmeta`. It broke fastboot on this phone in July.
- Never switch slots with `fastboot set_active` after an unfinished update.

There is no dependable rescue if the phone can no longer reach its bootloader screen. The low-level (EDL) tools need a OnePlus-signed file we do not have.

Even when everything works, this is less protected than GrapheneOS on a Pixel. [Most of its kernel protections are missing](../kernel/HARDENING.md), and the bootloader stays unlocked.

## Two questions to settle first

**1. The other slot probably holds old firmware.** The phone keeps two copies of everything, A and B. OxygenOS 17 runs from A. B was last used by OxygenOS 16, and an update package installs to B. **Do not install until B is known to hold 17.0.2.301.** The recommended way to get there is in [slots.md](slots.md).

**2. LineageOS first, or straight to ours?** The plan is to test the hardware with a LineageOS we build ourselves, without its firmware. Never use LineageOS's official installer on this phone, because it writes `abl` and `xbl`. If our LineageOS build is not practical, the fallback is to skip it. [lineageos.md](lineageos.md) explains both.

## Unresolved: trying our kernel first

We wanted to start our kernel once with `fastboot boot`, without saving it. **There is no working method yet, so this is not a step.**

- `fastboot boot` has worked on this phone with a kernel that uses OnePlus's own drivers.
- Ours needs its own matching drivers, which sit in `vendor_boot`, `vendor_dlkm` and `system_dlkm`. `fastboot boot` with a boot image does not replace those.
- So a failed trial would not show whether our kernel is bad, and OxygenOS is not expected to run with it.

Without this trial, the first real test of our kernel is starting recovery in step 5, after six partitions have been written. All six can be put back from the bootloader.

## Before the day

The order matters: steps 3 to 5 need root, and the bank test removes it.

1. 📱 **Full backup**, with a test restore. Check Ente, WhatsApp, Signal and Proton Authenticator from another device.
2. 📱 **Turn off automatic system updates** in OxygenOS, and leave them off until install day.
3. 📱 Save `persist`, `modemst1`, `modemst2`, `fsg` and `fsc`, encrypted. They are unique to this phone. This only reads them.
4. 📱 **Required: the slot check.** Run the [phone check](phone-check.md) while OxygenOS is still rooted. It must say `Slot check passed`. **If it fails, or cannot read either slot, do not start.**

   Why: our package checks for older firmware in the other slot while it installs, and stops if it finds any. On the first install, that stop comes after OxygenOS's starting partitions have been replaced, so OxygenOS probably won't start.

   **The result goes out of date** if OxygenOS updates or is reinstalled. Then run the check again.
5. 📱 **Only if slot B needs repair:** follow [slots.md](slots.md). The repair removes root, so the repeat check needs root put back. **The repair and putting root back each need your separate approval.**
6. 📱 **Bank test.** Put the stock kernel back, confirm root is gone, and use Starling and Virgin Money Credit Card, ideally for two weeks. If either fails, stop. This should not wipe anything.
7. **eSIM will not work on our system.** You need a physical SIM. If your number is on an eSIM, ask your network to move it, then turn eSIM off in OxygenOS before installing. Have a spare phone for calls and login codes.
8. 📱 Remove your Google account, so the phone does not ask for it after the wipe.
9. Copy `payload.bin`, the stock images and our signed files to Bazzite. Then check the way back is complete:

   ```
   python3 scripts/check_ota.py --stock payload.bin images
   ```

   It must say that all images match. On the Mac's copy it does.
10. Use Bazzite and a cable for everything below. Large transfers from the Mac failed in July.

## Install

Charge the phone above 60%. Unpack `images.zip` into a new, empty folder called `images`. Then, just before flashing, check that these are the files that passed:

```
python3 scripts/check_report.py report.json signed images
```

It must say `Every check passed` and `Build: ours, with the ad list`. For the LineageOS test, use `lineage-report.json`, `lineage-signed` and its own unpacked images, and look for `Build: LineageOS user`. **If it says `Do not install`, stop.**

1. 📱 Restart to the bootloader (`adb reboot bootloader`). Run `fastboot getvar current-slot` and write down the answer.
2. 📱 **Prove we can restore first.** Flash the stock `boot`, start OxygenOS, and check that it works. Go no further if this fails.
3. 📱🧨 **LineageOS test.** Do steps 4 to 8 below with the files from `lineage-signed`, then check calls, Wi-Fi, cameras, fingerprint and charging. Then try Starling and Virgin Money Credit Card, but only on a `user` build. **This deletes everything on the phone.** Use only files that `check_report.py` confirms. If you are using the fallback, skip this step.

   **Proposed plan change, waiting for your approval:** a bank failure here does not mean our build would fail, so write it down and carry on to step 4. The approved plan says to go back to OxygenOS. [lineageos.md](lineageos.md) explains why.

   LineageOS has no Google Play, so how to install the bank apps here still has to be worked out.
4. 📱 Restart to the bootloader and put our starting files on. After this OxygenOS will probably not start:

   ```
   for p in boot dtbo init_boot vbmeta vendor_boot recovery; do fastboot flash $p $p.img || break; done
   ```

   If any line fails, stop and use "The way back".
5. 📱 Choose recovery with the volume keys. **If it does not start, stop and use "The way back".**
6. 📱🧨 In recovery choose **Factory reset**, then **Format data**. **This deletes everything on the phone.**
7. 📱 Choose **Apply update**, then **Apply from ADB**, and run `adb sideload ota.zip`. Recovery must accept it without a signature warning.

   **If the install stops with an error, do not restart into it.** Choose **View recovery logs** and compare them with the table below. The phone has not switched slot and recovery should still work, but OxygenOS will probably not start. Use "The way back".
8. 📱 Restart. The first start can take several minutes. An orange warning about the unlocked bootloader is normal. If nothing changes after 15 minutes, or the phone gets hot, turn it off and use "The way back".

### What the anti-rollback check says

In recovery, use **View recovery logs**. For later updates, use `logcat -s update_engine`. The lines follow `Subprocess output:`.

| Line | Meaning |
|---|---|
| `arb_current: X, arb_target: Y, target_slot: Z`, then `anti-rollback check passed` | It worked. Slot 0 is A, 1 is B |
| `update stopped: the firmware in the target slot is older than the current one` | **Do not force it.** That slot needs matching firmware first |
| `update stopped: cannot open or read` ... `Permission denied` | Our SELinux rule is not working |
| Any other `update stopped:` | The `xbl_config` named in the line could not be read or understood. It can be in either slot |
| None of these | The check did not run. **Do not restart into the update** |

A stopped update shows as error 5 (`kPostinstallRunnerError`). This comes from the source code and has not been seen on a phone.

## Test, in this order

1. Starling and Virgin Money Credit Card
2. Calls both ways, texts, 4G and 5G. **Do not call 999 to test.** Ask your network how to confirm emergency calling
3. The [three driver and heat checks](#driver-and-heat-checks) below
4. Lock screen and restart, and charging
5. Wi-Fi, Bluetooth, cameras, fingerprint, NFC and GPS
6. Ads blocked with the VPN on, and nothing leaking with it off
7. One of our own updates

**If a bank app fails, try it again without the ad list before deciding anything.** The list allows the fraud-check services we know of, such as Sift and Forter, but blocks marketing and message services such as Braze. The list is built into the system, so this needs an update of ours [built without it](bazzite-day.md#build-without-the-ad-list). It installs over the first one and does not wipe the phone. If the app then works, "Blocklist and bank apps" in [device/NOTES.md](../device/NOTES.md) lists which names to allow, in order. If the app works without the list, the list is the problem, not the build.

These tests are on our own build. **Go back if** either bank still fails without the ad list, emergency calling cannot be confirmed, encryption or charging fails, SELinux would have to be weakened, or the phone keeps restarting.

### Driver and heat checks

About 126 drivers that OxygenOS loads are not in our system. "Drivers stock loads and we do not" in [device/NOTES.md](../device/NOTES.md) lists them and what we know about each. These checks look for anything we missed.

**1. Loaded drivers.** 📱 Turn on USB debugging, connect the phone to Bazzite and run this in the project folder. It only reads:

```
names() { sed 's/.*\///; s/\.ko$//; s/-/_/g' "$@" | LC_ALL=C sort -u; }
adb shell cat /proc/modules | cut -d' ' -f1 | names > WORK_DIR/loaded.txt
names kernel/baseline/{system_dlkm,vendor_boot,vendor_dlkm}.modules.load > WORK_DIR/stock.txt
names WORK_DIR/kernel-C/modules.load.{system_dlkm,vendor_boot,vendor_dlkm} > WORK_DIR/ours.txt
cat device/exclude_drivers.txt WORK_DIR/grapheneos/device/oneplus/sm8850-common/modules.blocklist |
  sed 's/#.*//; s/^blocklist //; s/ .*//; /^$/d' | names > WORK_DIR/not-wanted.txt
wc -l WORK_DIR/loaded.txt
LC_ALL=C comm -12 WORK_DIR/stock.txt WORK_DIR/ours.txt | LC_ALL=C comm -23 - WORK_DIR/not-wanted.txt | LC_ALL=C comm -23 - WORK_DIR/loaded.txt
```

- `loaded.txt` should have hundreds of lines. If it is empty, the phone did not allow the reading, and the rest means nothing. GrapheneOS's rules do allow it without root, but we have not tried it on a phone.
- The last command prints drivers that OxygenOS and our system should both load, but that are not loaded. It leaves out drivers that we do not ship on purpose, or that are blocked from loading, such as the test driver `ipclite_test`. **Each one needs an explanation,** above all for charging, heat, storage, display, touch, audio, modem or cameras.
- A name there is not always a fault. The lists say what the phone tries to load, and a driver may stop by itself if its hardware is absent.

**2. Heat under a long load.** 📱 OnePlus's own limit on time at top speed (`cpufreq_bouncing`) is missing from our system. Play a demanding game or record video for about 20 minutes, first not charging and then charging. Stay with the phone. **Stop if it gets uncomfortably hot, shuts down or stops charging,** and do not use it until we know why. The 20 minutes is a suggestion, not a measured limit.

**3. The unknown chip.** 📱 The phone has a small chip, `icc_mcu`, and we do not know what it does. Our system has no driver for it. Soon after a restart, run `adb bugreport report.zip`, then:

```
unzip -p report.zip 'bugreport-*.txt' | grep -i icc_mcu
```

Write down what it prints, and any feature that works on OxygenOS but not on ours. Finding nothing does not show that the chip is unimportant. The report holds personal details, so do not share it, and delete it afterwards.

Turn USB debugging off when you have finished.

**If the phone freezes,** hold the power button until it restarts. OnePlus's drivers that restart a frozen phone are missing too, so it may not do it by itself.

## The way back to OxygenOS 17.0.2.301

🧨 **This wipes the phone.** Our build never writes firmware, so firmware does not need restoring. Our installer does remove OnePlus's eight `my_` system partitions, which must be created again.

These commands are **untested**. Go through them with someone, or with Claude, before install day.

1. 📱 In the bootloader, note the slot (`fastboot getvar current-slot`) and set it below. Then restore OnePlus's starting files:

   ```
   s=a    # or b
   for p in boot init_boot vendor_boot dtbo recovery pvmfw vbmeta vbmeta_system vbmeta_vendor; do
     fastboot flash ${p}_$s $p.img || break
   done
   ```

2. 📱 Run `fastboot reboot fastboot`. Check that `fastboot getvar is-userspace` says `yes`.
3. 📱 Put the system partitions back:

   ```
   system="system system_ext product vendor odm vendor_dlkm system_dlkm"
   extra="my_product my_engineering my_stock my_heytap my_carrier my_region my_bigball my_manifest"
   for p in $extra; do fastboot create-logical-partition ${p}_$s 0 || true; done
   for p in $system $extra; do fastboot flash ${p}_$s $p.img || break; done
   ```

   An error saying a partition already exists is fine. If there is not enough space, stop: leftovers from our system need removing first.
4. 📱🧨 Choose recovery, then wipe data. **This deletes everything on the phone.**
5. 📱 Restart. Check your PIN, calls and Wi-Fi, then restore your backup.

If a command fails and later ones all fail too, run `fastboot reboot bootloader` and carry on from the step that failed. That fixed it in July.
