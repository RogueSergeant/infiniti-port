# Device notes

**Unbuilt.** No part of this has been compiled or started on a phone. Everything below comes from static checks on 24 December 2026.

## Proven

- The GrapheneOS tag 2026121600 has a valid signature. The signing key file is identical at three official places.
- All 44 added repositories are pinned to full commits that exist on their named branches. None clashes with GrapheneOS's paths.
- Every patch applies exactly, without moved lines. Running `apply.sh` twice gives the same tree.
- The full SELinux policy compiles with its neverallow rules, for user and userdebug, system and recovery. No domain is permissive (`su` in userdebug aside). It was compiled as one policy with `checkpolicy` from GrapheneOS's own source.
- Each HAL in the 93 checked manifests is in a framework matrix. The one exception is fastboot, which only recovery uses.
- The product makefiles parse. Each file they copy from the device, OnePlus and Qualcomm folders exists.
- The update contains 15 partitions, all created by the build. Adding a firmware partition stops the build.

## Drafted, not proven

- Whether modules compile and link, and whether the ramdisks and images are right.
- The kernel folder. `apply.py` describes the layout it needs, but no kernel has gone through it yet.
- All hardware: calls, Wi-Fi calling, charging, thermal limits, NFC, fingerprint, camera and audio.
- App overlays for Wi-Fi, NFC, phone, secure element and carrier settings were not checked against GrapheneOS's resources.

## What differs from LineageOS

- **Verified boot:** `--flags 3` and the public test keys are gone. `apply.py` makes a throwaway key in `out/` for the build. Signing must replace it, and the release check must confirm that.
- **Firmware:** the `radio` folder, holding all 41 partition images, is deleted. Firmware files inside vendor and odm stay (GPU, touch, camera, fingerprint). `pvmfw` is Android's own build.
- **Removed:** trusted UI, casting, face unlock, Alipay and IFAA payment, hotword, Qualcomm data collection and diagnostics, Google eSIM app, and Lineage's HALs and settings.
- **Kept:** charging, thermal, power, modem, fingerprint and the eSIM switch service, which may control the second SIM slot.
- **eSIM is not supported.** Turn eSIM off in the stock settings before installing.
- **Location:** satellite assistance data will not download, so a first fix may be slow.
- **Remote key provisioning** uses GrapheneOS's server.

## First build: likely failures

1. Missing standard headers in Qualcomm code. We fixed the ones the corvette port reported and have not looked for more.
2. Kernel headers: `include/` must have Qualcomm's audio and display headers in `audio/` and `display/`.
3. A module name defined twice, or a dependency Lineage's build provided. The name scan covered the added repositories, not all of GrapheneOS.
4. Vendor library checks: symbols that a proprietary library needs and GrapheneOS lacks. Only the libraries behind our patches were examined.
5. Image assembly: vendor ramdisk contents, `system_dlkm` load list and partition sizes.

## First start: likely failures

- The proprietary files come from the Indian release, CPH2745 17.0.2.301. Compare them with the EU phone's own before installing.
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
PORT_NETWORK=1 PORT_TREE=SOURCE_TREE CHECKPOLICY=... pytest tests
```

Without those variables, the tests that need downloads or a source tree are skipped.
