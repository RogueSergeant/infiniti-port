# One-time phone check

One script reads everything we still need from the phone, so you should only be asked once, or twice if slot B needs repair. 📱 **It touches the phone but only reads.** It has been tested against a stand-in phone, and **has not been run on the real one**. Ask before running it.

## What it answers

1. **Does slot B hold 17.0.2.301 firmware?** It compares all 41 firmware partitions and 9 startup partitions in both slots with our saved copies.
2. **How big are `vbmeta`, `vbmeta_system`, `vbmeta_vendor` and `pvmfw`?** This replaces our assumed sizes.
3. **Has the last update finished?** It also asks whether slot B can still start, but expect no answer. See below.
4. **Which firmware versions are on each slot, and what is their downgrade-protection number?**
5. **Is the original 17.0.2.301 package still on the phone, and does it forbid reinstalling?**
6. **Does the phone support protected virtual machines?**

**Whether slot B can start will show as `unknown`,** because OxygenOS 17.0.2.301 does not include Android's `bootctl` tool. That does not fail the check. The script reads the update state from where the tool would: 64 bytes of the `misc` partition, and the updater's own state file.

If it reports an unfinished update, do not restart or install anything to clear it. Bring the saved output to the next session.

**Not read:** the downgrade number fixed in the chip. We know of no safe way to read it from Android. The script also leaves out the serial number, your files' names, and your phone's unique partitions (`persist` and modem calibration).

## How to run it

1. Check that the saved images are complete and undamaged. This does not touch the phone:

   ```
   python3 scripts/check_ota.py --stock payload.bin STOCK_IMAGES_DIR
   ```

   It must say that all images match.
2. Turn on USB debugging, connect the phone to the Mac, and allow root for the shell when asked.
3. Run:

   ```
   python3 scripts/read_phone.py STOCK_IMAGES_DIR NEW_OUTPUT_FILE
   ```

   `STOCK_IMAGES_DIR` is the folder of saved 17.0.2.301 images. Save the output in the private folder, not in this project.
4. Remove the shell's root permission in the KernelSU app, then turn USB debugging off again. Do both even if the check failed.

The last line must say `Slot check passed`. That needs a CPH2747, no unfinished update, every partition read, 17.0.2.301 firmware in both slots, and a downgrade number in the target slot that is not lower than the one in use. If it says `Do not start the first install`, see [slots.md](slots.md).

**When to run it:** before the bank test in [install-day.md](install-day.md), because that test removes root. Run it again after any OxygenOS update or reinstall, because the old result no longer counts. Keep automatic system updates off until install day.

It should take a few minutes at most. `boot` in slot A is expected to differ while the phone is rooted. Any difference in slot A's **firmware** is unexpected: stop and look into it.
