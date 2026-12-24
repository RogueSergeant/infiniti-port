# infiniti-port

Unofficial, experimental work towards running GrapheneOS on the OnePlus 15 (`infiniti`). Nothing here has been shown to boot.

This project is not affiliated with or endorsed by GrapheneOS, LineageOS or OnePlus. Please do not ask them for support with it.

It contains patches, pinned source lists, device configuration, build scripts and tests. It contains no OnePlus firmware, proprietary files or signing keys.

- The bootloader must stay unlocked. Locking it with a custom system may permanently brick the phone.
- There is no verified boot protection while it is unlocked.
- This is not GrapheneOS's hardened kernel, and it is older. Most of GrapheneOS's extra kernel protections are missing, including blocking USB data while the phone is locked. See `kernel/HARDENING.md`.

Kernel patches are GPL-2.0. Other files keep the licence of the project they came from, and original files are Apache-2.0.
