# What the final checks cover

`build.sh` runs these on the signed files. Any failure means do not install.

| Script | What must be true |
|---|---|
| `check_modules.py` | Every expected driver is present, matches our kernel, and finds everything it needs. Every file named in a load list exists |
| `check_avb.py` | Images fit their partitions, are signed with our key, match their recorded hashes, and have verification flags of 0 |
| `check_system.py` | A `user` build with SELinux enforcing, no root tools, and no public test keys on apps or modules |
| `check_ota.py` | The update is signed by us, its hashes match the checked images, and it contains only the 16 expected partitions, with no firmware |

`scripts/stock_baseline.json` holds the values from OxygenOS 17.0.2.301 (CPH2747) that these compare against.

## Known gaps

- **pvmfw:** Android's signing tool has no option for the key inside this image, so that inner signature may still use Android's public test key. The check allows any inner key there. The image's hash is still covered by `vbmeta_system`, which we sign.
- **Assumed sizes:** the three `vbmeta` limits (64 KiB) are assumed and the `pvmfw` limit (1 MiB) is LineageOS's value. Neither was read from the phone.
- **Driver order:** dependency order is not required, because OnePlus's own lists do not follow it either.
- **Real files:** the update and startup-image checks were tried on OnePlus's files. No finished build of ours exists, so the whole set has run only on small made-up releases.
- **Starting up:** no offline check can show that the phone starts, or that calls, cameras or banking apps work.
