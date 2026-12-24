# Kernel notes

For the independent reviewer. Nothing here has been started on a phone.

## Files

| File | Purpose |
|---|---|
| `sources.json` | Every source and toolchain, pinned to a full commit. `ci` marks the five the core build fetches |
| `patches/STAGE/series`, `tree` | Patch order, and the Git tree the stage must produce on top of `patches/base` |
| `apply.sh` | Applies stages exactly. Stops on fuzz, a moved hunk, an unlisted patch or a different resulting tree |
| `check_patches.py` | Downloads each GrapheneOS original and compares author, date and every added and removed line |
| `check_flags.py` | Compares flag bits and SELinux types with the GrapheneOS release |
| `check_config.py` | Checks address space, page table levels, page size, and that Kconfig kept every defconfig value |
| `build.sh`, `fetch.py` | The core build that CI runs |
| `build_full.sh`, `record.py`, `collect.py`, `dist_files.txt` | The whole LineageOS kernel with drivers, for the Linux PC. **Unproven** |
| `baseline.py`, `baseline/` | Names-only lists taken from the stock 17.0.2.301 drivers |
| `check_symbols.py` | Fails if stock drivers import a symbol our build does not export, apart from one known case |
| `HARDENING.md` | What GrapheneOS's own kernel has that this one lacks |

## Licence

The files in `patches/` change the Linux kernel and are under its licence: GPL-2.0 only, with the syscall note. `COPYING` and the two files in `LICENSES/` are unchanged copies from the commit in `patches/base`. `COPYING` gives their paths in the kernel, `LICENSES/preferred/` and `LICENSES/exceptions/`.

## How LineageOS's kernel fits together

`snippets/kernel-6.12.xml` describes a complete Kleaf (Bazel) workspace at `kernel/platform/kernel-6.12`. Paths below are relative to it.

- `common` is Google's unmodified GKI source, `android16-6.12-2026-06`. OnePlus's changes are not in it.
- `build/kernel` is Kleaf. Three links put its `tools/bazel`, `MODULE.bazel` and `WORKSPACE.bzlmod` at the workspace root.
- `prebuilts/*` are Google's tools. `common/build.config.constants` selects clang `r536225` and Rust `1.82.0.p2`.
- `external/*` are Bazel rules and libraries. `bootable/*` and the Fuchsia SDK are for Google's generic bootloader.
- The device tree's `lineage.dependencies` adds `vendor/oneplus/sm8850` (Qualcomm and OnePlus platform code), `sm8850-modules` and `sm8850-devicetrees`.

`BoardConfigCommon.mk` sets `TARGET_KERNEL_PLATFORM_TARGET := canoe_perf`, so `vendor/lineage/build/tasks/kernel.mk` runs `//vendor/oneplus/sm8850:canoe_perf_dist`. That builds against `:msm_kernel_build`, which defaults to `//common:kernel_aarch64`. The vendor drivers are therefore built against `common`, and our patches belong only there.

Most manifest entries follow the moving branch `main-kernel-2025`. `sources.json` records the commit each one had when this was written, so a full build must use those rather than the branch.

## Patches

`01-flags` 1 to 11 and `02-va48` 1 to 6 are GrapheneOS commits. Each header keeps the original author and date and names the source commit. Line positions were regenerated for our base. The added and removed lines are identical to the originals, which `check_patches.py` proves. It does not prove that hand-placed lines are in the right place, so check these.

### Merge 1: `481a3f50ab`, policy type lookup

GrapheneOS's branch is 6.12.119 and has a newer `sel_write_load()`. Only the lookup block in that function failed to apply, because the line above it is `goto out;` here and `goto out_unlock;` there. The labels do not mean the same thing:

| | Our base (6.12.81) | GrapheneOS (6.12.119) |
|---|---|---|
| `out:` | unlocks `policy_mutex`, then frees | frees only |
| `out_unlock:` | does not exist | unlocks, then falls through to `out:` |

The block says `goto out`. In our base that unlocks and frees correctly. In GrapheneOS's branch it appears to leave `policy_mutex` locked when a type is missing. **Do not copy a later version of this function without checking its labels.**

`01-flags/0012` is our own change. With only the original block:

- types were written to live state one at a time, so a missing type left a mixture
- the lookup ran after `sel_make_policy_nodes()` had swapped the selinuxfs entries, so a rejected policy left its entries behind
- on the first load there is no old policy, so `selinux_policy_cancel()` dereferenced NULL. That flaw is in the base, but a missing type makes it easier to reach

The function now runs in this order: parse, look up types into a local copy, make selinuxfs entries, publish the types, commit.

| Failure | Lock | `data` | New policy |
|---|---|---|---|
| Position or size check | not taken | not allocated | none |
| Permission, allocation or copy | released at `out` | freed (`vfree(NULL)` is safe) | none |
| `security_load_policy()` | released | freed | freed by that function |
| Type lookup | released | freed | freed by `selinux_policy_cancel()` |
| `sel_make_policy_nodes()` | released | freed | freed by `selinux_policy_cancel()` |

Remaining limit: types are published just before the policy that defines them, without a lock for readers. During a policy reload, another CPU could briefly compare old and new type numbers. Android loads its policy once at boot, before any app or zygote runs. Publishing first means the types are valid as soon as SELinux is marked ready.

### Merge 2: `41fdf400ab`, audit messages

The surrounding text differs in three files. `hooks.c` applied unchanged.

- `include/uapi/linux/audit.h`: our base has no Landlock message numbers. The new number, 1499, follows `AUDIT_IPE_POLICY_LOAD` and is unused.
- `include/linux/lsm_audit.h`: the declaration goes before `common_lsm_audit()`, as in the original.
- `security/lsm_audit.c`: `static` is removed. Our base takes `struct common_audit_data *`, which matches the added declaration. GrapheneOS's branch has `const` in the definition only.

`0011` then fixes the parent walk this patch adds, so the two must stay together.

### Small merges: `ef4d6fb8f3` and `0c7ad4bd56`

One line each in arm64 `microdroid_defconfig`, whose neighbouring lines differ. It is placed after `CONFIG_CFI_CLANG`. We do not build that kernel. If we ever do, note that GrapheneOS skips the type check there and this series does not.

## Address space

Stage A and B must resolve to 39-bit, 3 levels. Stage C must resolve to 48-bit, 4 levels, 33 random mmap bits. All use 4K pages. `build.sh` checks the unmodified tree first in every stage, then the patched one.

`FLAG_COMPAT_VA_39_BIT` gives a program the old 39-bit layout. The thread flag is set on exec and nothing in these patches clears it, so programs it later starts keep it. This is GrapheneOS's behaviour, unchanged.

## What the CI build does not cover

CI runs `make` with Google's compiler, not Kleaf, because the full workspace is too large. Compared with LineageOS's build:

- symbols are not trimmed to the KMI list and the KMI is not enforced
- host tools link against Ubuntu's libraries
- the version string is shorter
- no vendor drivers are built

It shows that the patches compile and link with the right compiler and give the right configuration. It does not produce a kernel for the phone. Modules are signed with a key made during each build, so `Image` hashes differ between runs. Neither the key nor the kernel is uploaded.

## Full build

`build_full.sh STAGE WORK_DIR OUT_DIR` runs the same Bazel command as LineageOS, using only the commits in `sources.json`. Its Bazel step has finished for all three stages, on GitHub (run 51609200248, commit a5fd822), so LineageOS's kernel, drivers and device trees compile from these pins, with and without our patches. `collect.py` then stopped because two drivers export the same five names. They are two builds of one video driver, `video.ko` and `msm_video.ko`; LineageOS's load lists and stock use `msm_video.ko`, so `collect.py` leaves the other out. The fixed `collect.py` finishes on stand-in drivers made from the saved records of all three stages. **It has not yet run on the real drivers**, and nothing has been tried on a phone.

The builds took 71 to 98 minutes on a 16 GB GitHub runner. Sampled once a minute, memory in use peaked at 4.8 GB and disk use at 35 GB, using `TRIM=1`.

In each stage every driver in the load lists was built, and every symbol and checksum the 640 drivers import is provided. Stage A and B drivers have the same checksums. All 640 stage A drivers have wrong checksums for stage C's kernel, so never mix them.

`--dry-run` checks the host, that every pinned commit can be downloaded, and that the patches apply. It says nothing about whether the drivers compile.

Differences from LineageOS's own build:

- projects are fetched by commit instead of with `repo`, and the project list Kleaf needs is written by `fetch.py`
- stages B and C are committed locally with fixed details, so the version string is repeatable

If a check fails after the build, the output stays in `WORK_DIR`. Fix the script and repeat the same command with `--collect`: it skips the downloads and the build. It refuses if the last build in `WORK_DIR` did not finish or was another stage.

`dist_files.txt` names every file LineageOS's rules install: 640 drivers, 12 `.dtb` files, 24 `.dtbo` files and 35 others. It matches the finished builds exactly. `qti_battery_charger.ko` is not there although its option is on: LineageOS has commented out that folder in `drivers/power/modules.bzl`. Nothing needs it, because `oplus_chg_v2.ko` provides the three functions other drivers use from it. It includes all 476 drivers in LineageOS's load lists, 55 vendor drivers that no load list mentions, and 21 of Google's own test drivers. The core kernel's `vmlinux.symvers` is not installed, so `build_full.sh` takes it from the build output. The `Module.symvers` that is installed is an empty placeholder.

`record.py` runs before anything can fail on the contents. It writes `WORK_DIR/record`: sizes and hashes of every file, differences from `dist_files.txt`, load lists, header names, driver versions, imported checksums and the merged `Module.symvers`. It never copies drivers or images.

Each stage prints 584 compiler and configuration warnings, the same number with and without our patches. 548 are redefined names in device tree headers, and 508 of those are for another phone. The other 40 include our phone: one header changes the meaning of the regulator mode names, so `L2F` gets modes 1 and 2 where the source seems to intend 2 and 3. The stock 17.0.2.301 firmware has the same values, so leave it alone.

`collect.py` then writes the layout `scripts/check_modules.py` and `device/apply.py` read. LineageOS's build installs the audio headers without their `audio/` folder; `collect.py` puts it back, because `device/apply.py` expects it. It stops if a driver in a load list was not built, if any driver has a different version string, or if two export the same symbol. The merged `Module.symvers` is made from the kernel's list and the checksums inside each finished driver. That method was tried on the stock drivers: all 3,502 checksums they import from each other matched.

## Baselines

`baseline.py` reads the extracted `lib/modules` folders of `vendor_boot`, `vendor_dlkm` and `system_dlkm`. `core_symbols_needed.txt` lists what vendor drivers import and no other vendor driver provides, so it must come from `common`. Two kernel builds are present: the vendor drivers and Google's own modules have different version strings.

## Core build results

GitHub run 51582652452 (commit a256aa6) built stages A, B and C. A and B have 39-bit addresses and 3 page table levels, C has 48-bit and 4 levels, and all use 4K pages. This proves they compile, not that they start.

- All three have the same 19,793 exported symbols. A and B have identical checksums. Stage C changes 10,158 of them, so drivers built for A or B will not load on C: every driver must be rebuilt.
- One symbol that stock drivers import is missing: `__tracepoint_android_vh_sca_migrate_same`, a scheduler hook Google added after our base (it is in `android16-6.12-2026-09`). Only OnePlus's `oplus_bsp_sched_ext` imports it. LineageOS has neither that driver nor its source, so the port loses OnePlus's scheduler extension, as LineageOS does. `check_symbols.py` fails the build if anything else goes missing.
- That run's report also names `free_zram_is_ok`. That was a mistake in our baseline, since fixed: OnePlus's own `zram.ko` provides it, not the core kernel.
