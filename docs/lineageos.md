# LineageOS on this phone

**Do not use LineageOS's official installer.** It writes the bootloader, which we never do. We build LineageOS ourselves, without the firmware.

## What the official install page writes

Checked on 24 December 2026, against the page and the 23 December build (`lineage-24.0-20261223-nightly-infiniti-signed.zip`). We read the package's own partition list without downloading the whole file.

| Step on the page | Partitions written | On our never list |
|---|---|---|
| Unlock the bootloader | None, but it wipes the phone. Already done on this phone | None |
| Flash additional partitions | `boot`, `dtbo`, `init_boot`, `vbmeta`, `vendor_boot` | None, but see `vbmeta` below |
| Flash recovery | `recovery` | None |
| Format data | Your data. **This deletes everything on the phone** | None |
| Install the zip | 57: the 16 system partitions and 41 firmware partitions, in the slot not in use | ⚠️ **`abl`, `xbl`, `xbl_ac_config`, `xbl_config`, `xbl_ramdump`** |

- **Its separate firmware update page** writes the same 41 firmware partitions to **both** slots. Do not follow it either.
- **Not written by any of these:** `efisp`, `persist`, `modemst1`, `modemst2`, `fsg` and `fsc`.
- **The six separate image files** (`boot`, `dtbo`, `init_boot`, `vbmeta`, `vendor_boot`, `recovery`) are identical to the copies in the zip. They contain no firmware.
- **`vbmeta` has verification turned off** (flags 3). Ours must be 0, so we do not use the official `vbmeta`.
- **40 of the 41 firmware images match OxygenOS 17.0.2.301.** `engineering_cdt` differs. Later builds may carry different firmware.

The 41 firmware partitions: `abl`, `aop`, `aop_config`, `bluetooth`, `cpucp`, `cpucp_dtb`, `dcp`, `devcfg`, `dsp`, `engineering_cdt`, `featenabler`, `hyp`, `hyp_ac_config`, `imagefv`, `keymaster`, `modem`, `multiimgoem`, `multiimgqti`, `oplus_sec`, `pdp`, `pdp_cdb`, `qupfw`, `secretkeeper`, `shrm`, `soccp`, `soccp_dcd`, `soccp_debug`, `splash`, `spuservice`, `tme_config`, `tme_fw`, `tme_seq_patch`, `tz`, `tz_ac_config`, `tz_qti_config`, `uefi`, `uefisecapp`, `xbl`, `xbl_ac_config`, `xbl_config`, `xbl_ramdump`.

## Our build (the default)

`build.sh --lineage` uses the same source versions as that official build, with three differences:

- The 41 firmware partitions are removed.
- Verification stays on.
- It is signed with our keys.

`lineage-check` then refuses the result if it contains any partition beyond the expected 16. The same partition check, given the official zip's list, rejects it.

It is a `userdebug` build, the kind LineageOS releases. That makes it easier to investigate problems and **less secure, so use it only for testing**, not for banking or daily use.

**Not tested yet:** nothing has been built. LineageOS does not test it with verification on, so it may need fixes. Leaving out the firmware also means the slot it is installed to must already hold 17.0.2.301. See the first question in [install-day.md](install-day.md).

## Fallback

If this build proves impractical, skip LineageOS and start with our own build and its own recovery. No LineageOS image goes on the phone. The cost is that if something does not work, we cannot tell whether LineageOS has the same problem.
