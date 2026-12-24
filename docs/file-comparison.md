# Do LineageOS's files match our phone's firmware?

Yes. LineageOS lists 2,349 OnePlus and Qualcomm files for this phone, taken from the Indian model (CPH2745, 17.0.2.301). We compared them with the EU firmware (CPH2747, 17.0.2.301) and with the copies TheMuppets publish, which the build downloads.

| Result | Files |
|---|---|
| Identical | 2,305 |
| Identical once LineageOS's documented text or name change is applied | 25 |
| Only library names or links changed, as documented. Code and data are identical | 14 |
| Apps rebuilt by LineageOS | 2 |
| Different, explained below | 3 |
| Missing from our firmware, or published but not listed | 0 |

## The five that need explaining

- **`vendor/etc/thermal-engine.conf` and `vendor/etc/charger_cool_down.conf`:** LineageOS generates these from OnePlus's heat settings. Running its generator on our firmware gives exactly the published files.
- **`odm/lib64/soundfx/libOplusSpatializerAidl.so`:** one instruction out of 168,780 differs. It is the change LineageOS documents in `blob-patches/libOplusSpatializerAidl.py`.
- **`HotwordEnrollmentX...apk` and `HotwordEnrollmentY...apk`** ("Hey Google" setup): LineageOS changes the minimum Android version, which rewrites their resource files. Their program code is identical.

## Firmware images

TheMuppets also publish 41 firmware images. 40 are identical to ours, and `engineering_cdt.img` differs. **Our build includes none of them.**

LineageOS's official installer does write all 41, including the bootloader (`abl`, `xbl`), so it must not be used on this phone. See [lineageos.md](lineageos.md).

## How it was checked

`scripts/compare_blobs.py` read each file from the EU images and compared it with the published file's Git hash, or its SHA-256 for large files. Text changes were repeated exactly. For changed libraries, every section except the linking tables had to match, and the new library list had to be the documented one.

Versions: `android_device_oneplus_infiniti` `17e40e73`, `android_device_oneplus_sm8850-common` `8df7efa2`, `hardware_oplus` `49be22f1`, TheMuppets `infiniti` `1b3daa44` and `sm8850-common` `ce9ff01c`.

This shows the files are the right ones. It does not show that they work with GrapheneOS.
