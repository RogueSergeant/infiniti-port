# Bazzite day: building on the PC

Nothing here touches the phone. **Keep the phone unplugged from the PC all day.**

None of this has run on the real PC yet. The scripts have been tested with stand-in tools only.

## 1. Check the PC (about 5 minutes)

Pick a folder on an SSD, with no spaces in its path. It is called `WORK_DIR` below. Free space needed:

| Plan | Free space |
|---|---|
| Our build only | 400 GB |
| Ours and LineageOS, one after the other, deleting the first one's source code in between | 400 GB, plus about 20 GB for the results you keep |
| Both kept at the same time | 800 GB |

LineageOS asks for 400 GB for its own build. The figure for ours is the same allowance, not a measurement. In a Bazzite terminal:

```
git clone https://github.com/RogueSergeant/infiniti-port
cd infiniti-port
bash scripts/check_host.sh WORK_DIR
```

If you will keep both builds, add the larger size: `bash scripts/check_host.sh WORK_DIR 800`.

It briefly creates one temporary folder in `WORK_DIR` and changes nothing else. **Any `FAIL` means stop.** `WARN` is fine for now. With less than 64 GB of memory you will see one about memory. Read the next part first.

### Is 32 GB of memory enough?

**We do not know. Plan for 64 GB if you can.** The sources disagree:

| Source | What it says |
|---|---|
| [GrapheneOS](https://grapheneos.org/build) | 32 GiB or more |
| [LineageOS](https://wiki.lineageos.org/devices/infiniti/build/) | 64 GB for recent versions. Less memory means a slower build |
| [Google](https://source.android.com/docs/setup/start/requirements) | At least 64 GB |
| [Emteria](https://emteria.com/blog/android-17-ram-build-requirement), a company that builds Android | Its Android 17 build ran out of memory at 53.6 GiB, before compiling anything. One report, for a different device |

On a 32 GB PC:

1. **Fewer jobs at once.** `build.sh` does this by itself for the Android stages: about 7 jobs on 32 GB. For fewer, put `BUILD_JOBS=4` in front of the command. It does not limit the kernel stages.
2. **Extra swap.** Fewer jobs do not help the step Emteria describes, which is one large program. That needs about 64 GB of swap on the SSD, on top of the free space above. It makes the build slower. **This changes the PC, so it needs your approval first.**
3. **Find out early.** The `emulator` stage starts with that large step. If its log says `Killed`, there was not enough memory.
4. **Turn the extra swap off before making keys or signing,** because swap can write unlocked keys to the drive. The scripts refuse to run while unencrypted swap on the drive is on. The build stops at `sign`. Turn swap off and run the same command again.

If it still runs out, the choices are more memory or a rented machine. Both cost money, so they are your decision.

## 2. Create the container

```
bash scripts/setup_container.sh WORK_DIR
distrobox enter infiniti-build
bash scripts/check_host.sh WORK_DIR
```

This makes an Ubuntu 24.04 container for the build. It installs nothing on Bazzite itself. To remove it later, run `bash scripts/setup_container.sh --remove`.

It always starts from the same Ubuntu image, with every package as it was on 24 December 2026, from Ubuntu's snapshot service. So a later rebuild gets the same tools, but no security fixes. The versions are saved in `WORK_DIR/container-packages.txt`.

Run everything below **inside the container**.

## 3. Get the source code and make the keys

`KEYS_DIR` is the full path of the folder for your signing keys, such as `/var/home/YOUR_NAME/infiniti-keys`. It must be outside `WORK_DIR`. Do not write it with `~`, which means something else inside the container.

```
bash scripts/build.sh --dry-run WORK_DIR KEYS_DIR
bash scripts/build.sh --until sources WORK_DIR KEYS_DIR
```

The dry run must list nine stages with no errors. The second command downloads well over 100 GB.

Then follow [signing-keys.md](signing-keys.md) to create the keys **and make both backups** before going on.

## 4. Build

```
bash scripts/build.sh WORK_DIR KEYS_DIR
```

| Stage | What it does | If it fails |
|---|---|---|
| `sources` | Downloads the exact GrapheneOS version and our extra parts | Usually the network. Run it again |
| `verify` | Checks GrapheneOS's signature and every version | **Stop.** Do not build |
| `emulator` | Builds normal GrapheneOS and starts it in an emulator | The PC or container is not set up properly |
| `kernel-A` | LineageOS's kernel and drivers, unchanged | **The biggest unknown.** We may not be able to rebuild every driver |
| `kernel-B` | A plus GrapheneOS's app protections | Our changes need work |
| `kernel-C` | B plus the larger memory layout | Our changes, or a driver that cannot cope |
| `system` | Checks that the phone's settings and module names fit GrapheneOS, then builds the full system | Expect several rounds of fixes here |
| `sign` | Asks for your passphrase and signs without a network | Usually the passphrase |
| `check` | Every offline check on the signed files | **Do not install** |

- It stops at the first failure. Fix the cause and run the same command again: finished stages are skipped, unless something they use has changed.
- Only one build can run at a time.
- Logs are in `WORK_DIR/logs`.
- It pauses at `sign` for the passphrase, so the full run is not completely unattended. Setting `KEY_PASSPHRASE` avoids that but is less safe.
- For a later update, delete `WORK_DIR/build_number` first, so the phone sees the new build as newer. The next number is always higher, even on the same day.

### If a kernel stage fails after the kernel was built

The kernel takes a long time to build. If only the last part failed, where the results are recorded and collected, it does not need building again:

1. **Keep `WORK_DIR`.** The finished build is in `WORK_DIR/kernel-src-A`, `-B` or `-C`. `build.sh` does not delete it, and you should not either.
2. See what went wrong in `WORK_DIR/logs/kernel-A.log`, and in `errors.txt` and `differences.txt` in `WORK_DIR/kernel-src-A/record`.
3. Get the fixed scripts.
4. Continue with:

   ```
   bash scripts/build.sh --collect-kernel WORK_DIR KEYS_DIR
   ```

A kernel whose build did not finish is built as usual. If the kernel's patches, sources or `kernel/build_full.sh` have changed since the build, it stops and tells you to run it without `--collect-kernel`, because that change needs a full rebuild. Fixes to `collect.py` and `record.py` do not.

Use `build.sh` for this, not `kernel/build_full.sh --collect` by hand. `build.sh` would not know that the stage is done and would build the kernel again.

This has only been tested with a stand-in for the kernel build.

### Build without the ad list

Only needed if a bank app fails on our build, to find out whether the ad list is the cause.

1. Copy `WORK_DIR/signed` and `WORK_DIR/report.json` somewhere safe, because the next build replaces them.
2. Delete `WORK_DIR/build_number`, as for any update. `build.sh` stops and tells you if you forget.
3. Run `bash scripts/build.sh --no-ad-list WORK_DIR KEYS_DIR`. It repeats only `system`, `sign` and `check`.

The source code and settings are the same, except for the hosts file. `check_report.py` then says `Build: ours, without the ad list`.

To go back, delete `build_number` again and build without the option. Install that new build, not the copy from step 1: the phone refuses builds older than the one it has.

## 5. Build LineageOS without its firmware

This separate build is for the hardware and bank checks on install day. Do not download LineageOS's official installer instead: [it writes the bootloader](lineageos.md).

```
bash scripts/build.sh --lineage --dry-run WORK_DIR KEYS_DIR
bash scripts/build.sh --lineage WORK_DIR KEYS_DIR
```

| Stage | What it does |
|---|---|
| `lineage-sources` | Downloads the exact versions used in LineageOS's 23 December 2026 build |
| `lineage-system` | Removes the firmware, keeps verification on, and makes a `user` build ([why](lineageos.md)) |
| `lineage-sign` | Signs with our keys, without a network |
| `lineage-check` | Runs the same checks as our own build, except the ones that need our kernel build ([details](release-checks.md)) |

It can run before or after our build, but not at the same time. The results are in `WORK_DIR/lineage-signed`. To free space afterwards, you can delete `WORK_DIR/lineage`, which holds only source code and build files.

If this build proves impractical, skip LineageOS. See the fallback in [lineageos.md](lineageos.md).

## 6. What you should have

- `WORK_DIR/signed/ota.zip` (the installer), `images.zip` and `target_files.zip`
- `WORK_DIR/report.json`
- `WORK_DIR/lineage-signed/` with the same three files, and `WORK_DIR/lineage-report.json`, if you built LineageOS

Confirm that the checks passed and that these are the files that were checked:

```
python3 scripts/check_report.py WORK_DIR/report.json WORK_DIR/signed
python3 scripts/check_report.py WORK_DIR/lineage-report.json WORK_DIR/lineage-signed
```

Each must say `Every check passed`. If it says `Do not install`, do not use those files. Signing again deletes the old report, so run the checks again afterwards.

Read `signed_by_their_own_maker` in the report. It should list only apps you recognise, such as GrapheneOS's own apps and Google's eSIM app.

A pass means the files are complete, consistent and signed by us. **It does not mean the phone will start.** It also does not make this as safe as GrapheneOS on a Pixel: [most of its kernel protections are missing](../kernel/HARDENING.md).
