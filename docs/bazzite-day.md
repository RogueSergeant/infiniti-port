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

It briefly creates one temporary folder in `WORK_DIR` and changes nothing else. **Any `FAIL` means stop.** `WARN` is fine for now. The check accepts 32 GB of memory, but LineageOS recommends 64 GB for this version. With 32 GB, builds may be slow or run out of memory.

## 2. Create the container

```
bash scripts/setup_container.sh WORK_DIR
distrobox enter infiniti-build
bash scripts/check_host.sh WORK_DIR
```

This makes an Ubuntu 24.04 container for the build. It installs nothing on Bazzite itself. To remove it later, run `bash scripts/setup_container.sh --remove`.

Run everything below **inside the container**.

## 3. Get the source code and make the keys

```
bash scripts/build.sh --dry-run WORK_DIR ~/infiniti-keys
bash scripts/build.sh --until sources WORK_DIR ~/infiniti-keys
```

The dry run must list nine stages with no errors. The second command downloads well over 100 GB.

Then follow [signing-keys.md](signing-keys.md) to create the keys **and make both backups** before going on.

## 4. Build

```
bash scripts/build.sh WORK_DIR ~/infiniti-keys
```

| Stage | What it does | If it fails |
|---|---|---|
| `sources` | Downloads the exact GrapheneOS version and our extra parts | Usually the network. Run it again |
| `verify` | Checks GrapheneOS's signature and every version | **Stop.** Do not build |
| `emulator` | Builds normal GrapheneOS and starts it in an emulator | The PC or container is not set up properly |
| `kernel-A` | LineageOS's kernel and drivers, unchanged | **The biggest unknown.** We may not be able to rebuild every driver |
| `kernel-B` | A plus GrapheneOS's app protections | Our changes need work |
| `kernel-C` | B plus the larger memory layout | Our changes, or a driver that cannot cope |
| `system` | The full system for the phone | Expect several rounds of fixes here |
| `sign` | Asks for your passphrase and signs without a network | Usually the passphrase |
| `check` | Every offline check on the signed files | **Do not install** |

- It stops at the first failure. Fix the cause and run the same command again: finished stages are skipped, unless something they use has changed.
- Only one build can run at a time.
- Logs are in `WORK_DIR/logs`.
- It pauses at `sign` for the passphrase, so the full run is not completely unattended. Setting `KEY_PASSPHRASE` avoids that but is less safe.
- For a later update, delete `WORK_DIR/build_number` first, so the phone sees the new build as newer.

## 5. Build LineageOS without its firmware

This separate build is for the hardware test on install day. Do not download LineageOS's official installer instead: [it writes the bootloader](lineageos.md).

```
bash scripts/build.sh --lineage --dry-run WORK_DIR ~/infiniti-keys
bash scripts/build.sh --lineage WORK_DIR ~/infiniti-keys
```

| Stage | What it does |
|---|---|
| `lineage-sources` | Downloads the exact versions used in LineageOS's 23 December 2026 build |
| `lineage-system` | Removes the firmware list, keeps verification on, and builds |
| `lineage-sign` | Signs with our keys, without a network |
| `lineage-check` | Runs the same no-firmware, signature and startup-image checks as our own build |

It can run before or after our build, but not at the same time. The results are in `WORK_DIR/lineage-signed`. To free space afterwards, you can delete `WORK_DIR/lineage`, which holds only source code and build files.

If this build proves impractical, skip LineageOS. See the fallback in [lineageos.md](lineageos.md).

## 6. What you should have

- `WORK_DIR/signed/ota.zip` (the installer), `images.zip` and `target_files.zip`
- `WORK_DIR/report.json` with `"passed": true`
- `WORK_DIR/lineage-signed/` with the same three files, if you built LineageOS

Read `signed_by_their_own_maker` in the report. It should list only apps you recognise, such as GrapheneOS's own apps and Google's eSIM app.

A pass means the files are complete, consistent and signed by us. **It does not mean the phone will start.**
