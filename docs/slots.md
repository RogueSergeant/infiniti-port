# Which slot to install to

> **Do not install until slot B is known to hold 17.0.2.301.** Nothing here has been tried on the phone.

## Recommendation

**Have OnePlus's own updater install the full 17.0.2.301 package again, then install ours as a normal update.** OnePlus's updater writes to the slot not in use, so afterwards both slots should have the same firmware.

1. Run the [one-time phone check](phone-check.md). If B already matches 17.0.2.301, skip to step 6.
2. 📱 Reinstall 17.0.2.301 with OxygenOS's **Local install**. Let it finish and restart from the phone's own button. This normally keeps your data, but take the full backup first. It also removes root.
3. 📱 **Put root back, only for the repeat check.** This needs its own approval. Start the saved rooted 17.0.2.301 kernel once with `fastboot boot`, which writes nothing to the phone, and allow root for the shell. The phone will be running from slot B by then, and this has not been tried there. If it does not work, stop and discuss it. Do not write the rooted kernel instead without a new approval.
4. 📱 Run the phone check again. It must say `Slot check passed`: all 41 firmware partitions match in **both** slots, and the target slot is not older.
5. 📱 Restart normally. That removes the temporary root, ready for the bank test.
6. Install our build as an update package, as [install-day.md](install-day.md) describes.

**This needs your approval,** because OnePlus's updater writes `abl` and `xbl` to slot B, as every OxygenOS update does. We still never write them ourselves.

**Unproven:** we found no confirmation that OxygenOS accepts the version it is already running. Android's own update code refuses only older builds, but OnePlus may add its own check. We also need the original package file. The Mac holds only the `payload.bin` from inside it.

If OxygenOS refuses, **stop**. Installing straight to A is then the option to discuss, not an automatic next step.

## Why not install straight to slot A?

A already has the right firmware, so writing our images there with fastboot avoids old firmware on day one. It has two drawbacks:

- It overwrites the working OxygenOS straight away.
- Our first normal update would go to B and meet the old firmware there. It only postpones the problem.

| | Update package, after fixing B (recommended) | Fastboot straight to A |
|---|---|---|
| Firmware on day one | Right, once both slots match | Right |
| OxygenOS during the install | Kept if there is room, see below | Overwritten |
| Checks while installing | Recovery checks signatures and hashes | None on the phone. We rely on our checks on the PC |
| Later updates | Normal, alternating between slots | Only by cable to A, with no spare copy. **Never install an update package** |
| Way back | Startup images, and possibly the system too | Startup images and the whole system |

## What happens inside

**The system area (`super`)** is one shared space, not two halves. OxygenOS uses 11.3 GB of the 17.1 GB available to one slot.

- **Snapshots:** an update stores its changes separately, then merges them after the new system has started properly. Merging cannot be undone. When it ends, Android marks the old slot unbootable.
- **Is there a fallback today? Probably not.** The Android 17 update should have finished merging, which leaves B unbootable. Installing to A does not lose a fallback we still have. The phone check will confirm this.
- **Installing our package from recovery:** recovery first tries to keep OxygenOS by using a snapshot. If there is not enough room, it **overwrites OxygenOS instead**. So a working fallback is not guaranteed. Even when it is kept, going back needs OxygenOS's startup images restored and another wipe.
- **Fastboot straight to A:** fastboot resizes each system partition, cancels any snapshot on it, and writes the partition table for both slots. OnePlus's eight `my_` partitions stay until removed. This must never be done while a merge is running: `fastboot getvar snapshot-update-status` must say `none`.

## Could old firmware on B block or brick the phone?

OnePlus's downgrade protection can stop older firmware from starting. The number in our 17.0.2.301 `xbl_config` is **0**. A [community tracker](https://github.com/Bartixxx32/Oneplus-antirollchecker) lists 0 for every CPH2747 version it covers, from 16.0.1.303 to 17.0.2.301. That suggests the old firmware on B would not be blocked.

It does **not** show that our system works with that firmware, and we have not read the number fixed in the phone's chip. The stop stays.

## Evidence

Read from source code, not tested on the phone. OnePlus's versions may differ.

| Finding | Source |
|---|---|
| Old slot marked unbootable after merging | GrapheneOS 2026121600, `update_engine` `cleanup_previous_update_action.cc` |
| Merge starts only from the new slot and has a "point of no return" | LineageOS `fs_mgr` `b1dd5c6c`, `libsnapshot/snapshot.cpp` |
| Updates never go to the running slot. Recovery overwrites the old system if a snapshot fails | `update_engine` `dynamic_partition_control_android.cc` |
| Only older builds are refused | `update_engine` `delta_performer.cc`, `CheckTimestampError` |
| Fastboot cancels snapshots and writes both partition tables | GrapheneOS `system/core` `fastboot/device/commands.cpp` and `utility.cpp` |
| Switching slot also switches which `xbl` starts | LineageOS `hardware_qcom_bootctrl` `25092672` |
| The saved package is a full one with all 65 partitions, firmware included | Our 17.0.2.301 `payload.bin` |
