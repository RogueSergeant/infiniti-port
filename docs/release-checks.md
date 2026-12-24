# What the final checks cover

`build.sh` runs these on the signed files. Any failure means do not install.

| Script | What must be true |
|---|---|
| `check_modules.py` | Every expected driver is present, matches our kernel, and finds everything it needs. Every file named in a load list exists |
| `check_built.py` | Every driver, `dtb` and `dtbo` in the system is exactly the one from our kernel build. Android's build strips debug information from most drivers, so this strips ours with the same tool and compares every byte |
| `check_avb.py` | Images fit their partitions, are signed with our key, match their recorded hashes, and have verification flags of 0 |
| `check_boot.py` | The kernel inside `boot`, and any in `recovery`, is exactly the one from stage C. No start option turns SELinux off |
| `check_system.py` | A `user` build, in the system and in recovery. SELinux enforcing, in the readable and the compiled policy. No root or debugging tools, and no public test keys on apps, modules or the code inside modules |
| `check_ota.py` | The update is signed by us, its hashes match the checked images, it contains only the 16 expected partitions with no firmware, and it requires the anti-rollback check, which SELinux allows to read both slots |
| `check_release.py` | Runs all of these. For our build, the ad list is there, or is left out if you asked for that. The report records which |
| `check_images.py` | `images.zip`, which install day flashes from, holds exactly the checked images and nothing else. The unpacked files that the other checks read are exactly those in `target_files.zip` |

The report records the SHA-256 of `ota.zip`, `images.zip` and `target_files.zip`. `check_report.py` confirms that a report passed and belongs to the files you have. Signing deletes the old report first.

**The LineageOS build** gets the same checks with two differences. Its kernel is not from our kernel stages, so its drivers are compared with each other and with the kernel version in `boot`. The larger memory layout is not required. A `userdebug` build may also have a short list of test-only SELinux exceptions.

**Stages A and B** have the same driver checksums, so `check_modules.py` cannot tell them apart. `check_built.py` and the kernel check can, because they compare whole files.

`scripts/stock_baseline.json` holds the values from OxygenOS 17.0.2.301 (CPH2747) that these compare against.

## Known gaps

- **pvmfw:** the outer signature may use Android's public test key. This is the only exception allowed. It is printed and saved as `known_exceptions` in the report. See below.
- **Assumed sizes:** the three `vbmeta` limits (64 KiB) are assumed and the `pvmfw` limit (1 MiB) is LineageOS's value. Neither was read from the phone.
- **Driver order:** dependency order is not required, because OnePlus's own lists do not follow it either.
- **Inside the images:** the system checks read the unpacked files that the images were made from. They do not open the finished system images.
- **Test keys:** public test keys are recognised from a fixed list. Apps packed inside a module are covered only by the module's own signature.
- **Kernel protections:** no check covers what our kernel lacks. See [kernel/HARDENING.md](../kernel/HARDENING.md).
- **Real files:** the update, startup-image, start-option and SELinux checks were tried on OnePlus's files. No finished build of ours exists, so the whole set has run only on small made-up releases.
- **Starting up:** no offline check can show that the phone starts, or that calls, cameras or banking apps work.

## pvmfw

`pvmfw` is a small program that starts protected virtual machines, which are kept separate even from Android. It involves three different things:

| What | What it protects | What we require |
|---|---|---|
| Its hash in `vbmeta_system` | Shows whether `pvmfw` was changed after signing | Must match, and `vbmeta_system` must be signed by us |
| The guest key stored **inside** it | Decides which virtual machines it will start as protected | Must be our key and no other. A public test key here **fails** |
| Its own outer signature | Very little here, because the hash above is what our startup images refer to | Ours or none. Android's `testkey_rsa4096` is reported as a known exception. Any other key **fails** |

The guest key matters most. With a public test key inside, anyone could sign a virtual machine that `pvmfw` would accept. Android's signing tool replaces that key with ours, and the check confirms it. Our first version of this check looked only at the outer signature and accepted any key there.

From the code, the signing tool should also remove the outer test signature when it rebuilds the image, so the exception may never appear. That is unproven until we have a real build.

**Should we leave `pvmfw` out? No.**

- The phone would keep OnePlus's copy, which trusts only OnePlus's guest key. We confirmed that key is inside the stock image. Virtual machines signed by us would then not start as protected.
- The other slot would keep a copy from an older version.
- `vbmeta_system` would no longer cover it.
- LineageOS ships its own `pvmfw` on this phone, so including it is the tested arrangement.

With the bootloader unlocked, none of this stops someone who has the phone in their hands from replacing these images.

## The most likely first false alarm

`kernel parts in system` compares every driver byte for byte. We worked out what Android's build does to drivers by reading its source at our exact version, not by running a build. So this check could fail on the first real build although nothing is wrong.

| It says | What it probably means |
|---|---|
| `cannot compare the vendor drivers` | The check could not find or run the strip tool. It says nothing about the drivers |
| `Every vendor driver differs and every system_dlkm driver is right` | Probably a false alarm. The build may do something to drivers that we do not know of |
| Only some drivers differ, or any in `SYSTEM_DLKM` | **Probably real.** The system holds drivers from another kernel build |
| `not the device trees` or `dtbo: not the one` | **Probably real,** for the same reason |

**Do not install in any of these cases.** Find the cause first. If it is a false alarm, the check has to be corrected, not skipped.
