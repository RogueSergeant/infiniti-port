#!/usr/bin/env bash
# Usage: build.sh A|B|C SOURCE_ROOT OUT_DIR RESULTS_DIR
# Build the core arm64 kernel (Image and in-tree modules) on x86-64 Linux.
# A: unmodified. B: app protection flags. C: flags and 48-bit addresses.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
stage=$1
root=$(realpath "$2")
mkdir -p "$3" "$4"
out=$(realpath "$3")
results=$(realpath "$4")
common=$root/common

case $stage in
  A) stages=() va=39 ;;
  B) stages=(01-flags) va=39 ;;
  C) stages=(01-flags 02-va48) va=48 ;;
  *) echo "unknown stage: $stage" >&2; exit 1 ;;
esac

clang=$root/prebuilts/clang/host/linux-x86/clang-r536225
rust=$root/prebuilts/rust/linux-x86/1.82.0.p2
export PATH=$clang/bin:$rust/bin:$root/prebuilts/clang-tools/linux-x86/bin:/usr/sbin:/usr/bin:/sbin:/bin
export LIBCLANG_PATH=$clang/lib
pahole=$root/prebuilts/kernel-build-tools/linux-x86/bin/pahole
"$pahole" --version
grep -qx CLANG_VERSION=r536225 "$common/build.config.constants"
grep -qx RUSTC_VERSION=1.82.0.p2 "$common/build.config.constants"

export ARCH=arm64 LLVM=1 LOCALVERSION="" RUSTC_FORCE_RUSTC_VERSION=rustc-android
export KCFLAGS=-D__ANDROID_COMMON_KERNEL__
export KCPPFLAGS="-ffile-prefix-map=$root=/proc/self/cwd"
export KRUSTFLAGS="--remap-path-prefix=$root=/proc/self/cwd"
export CLANG_AUTOFDO_PROFILE=$common/gki/aarch64/afdo/kernel.afdo
export KBUILD_BUILD_USER=build-user KBUILD_BUILD_HOST=build-host KBUILD_BUILD_VERSION=1
SOURCE_DATE_EPOCH=$(git -C "$common" log -1 --format=%ct)
export SOURCE_DATE_EPOCH
KBUILD_BUILD_TIMESTAMP=$(LC_ALL=C date -u -d "@$SOURCE_DATE_EPOCH")
export KBUILD_BUILD_TIMESTAMP

# The Makefile sets PAHOLE itself, so only the command line can override it.
kmake() { make -C "$common" O="$out" PAHOLE="$pahole" -j"$(nproc)" "$@"; }

# The unmodified tree must resolve to 39-bit, whatever the stage.
kmake gki_defconfig
python3 -I "$here/check_config.py" "$out/.config" 39 "$common/arch/arm64/configs/gki_defconfig"

if [ ${#stages[@]} -gt 0 ]; then
  "$here/apply.sh" "$common" "${stages[@]}"
  kmake gki_defconfig
fi
python3 -I "$here/check_config.py" "$out/.config" "$va" "$common/arch/arm64/configs/gki_defconfig"
cp "$out/.config" "$results/config"

# Kleaf rejects a defconfig that is not in this minimal form.
kmake savedefconfig
diff -u "$common/arch/arm64/configs/gki_defconfig" "$out/defconfig"

kmake rustavailable
kmake Image modules

# The build must not have changed the checked configuration.
cmp "$out/.config" "$results/config"
cp "$out/Module.symvers" "$out/include/config/kernel.release" "$results/"
(cd "$out" && sha256sum arch/arm64/boot/Image vmlinux && find . -name '*.ko' -printf '%P\n' | LC_ALL=C sort | xargs sha256sum) > "$results/SHA256SUMS"
python3 -I "$here/check_symbols.py" "$results/Module.symvers" "$here/baseline/core_symbols_needed.txt" > "$results/missing_symbols.txt"
