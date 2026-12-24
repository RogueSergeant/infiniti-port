#!/usr/bin/env bash
# Build everything in order, inside the container. Stops at the first failure. Run it again to continue.
# Usage: build.sh [--lineage | --no-ad-list] [--collect-kernel] [--dry-run] [--until STAGE] WORK_DIR KEYS_DIR
# Stages: sources verify emulator kernel-A kernel-B kernel-C system sign check
# --lineage builds LineageOS without its firmware instead. Stages: lineage-sources lineage-system lineage-sign lineage-check
# --collect-kernel does not build a kernel again if its last build finished. It only collects the results again.
# --no-ad-list builds ours without the ad list, to test whether the list is what stops an app.
# A finished stage is skipped, unless its inputs or an earlier stage it uses have changed.
set -euo pipefail

stages=(sources verify emulator kernel-A kernel-B kernel-C system sign check)
usage="Usage: build.sh [--lineage | --no-ad-list] [--collect-kernel] [--dry-run] [--until STAGE] WORK_DIR KEYS_DIR"
fail() { echo "$*" >&2; exit 1; }
original=("$@")
dry=
until=
lineage=
no_ads=
collect=
while [[ ${1:-} == --* ]]; do
  case $1 in
    --lineage) lineage=1; shift ;;
    --no-ad-list) no_ads=1; shift ;;
    --collect-kernel) collect=1; shift ;;
    --dry-run) dry=1; shift ;;
    --until) until=${2:?$usage}; shift 2 ;;
    *) fail "$usage" ;;
  esac
done
ad_list=${no_ads:+without}
ad_list=${ad_list:-with}
[[ -z $lineage || -z $no_ads ]] || fail "--no-ad-list is only for our own build"
[[ -z $lineage || -z $collect ]] || fail "--collect-kernel is only for our own build"
[[ -z $lineage ]] || stages=(lineage-sources lineage-system lineage-sign lineage-check)
until=${until:-${stages[${#stages[@]}-1]}}
[[ " ${stages[*]} " == *" $until "* ]] || fail "Unknown stage: $until"
work=${1:?$usage}
keys=${2:?$usage}
repo=$(cd "$(dirname "$0")/.." && pwd)
tree=grapheneos
[[ -z $lineage ]] || tree=lineage
src=$work/$tree
common=device/oneplus/sm8850-common
# LineageOS releases userdebug. user is closer to our own build.
variant=${LINEAGE_VARIANT:-user}
[[ $variant == user || $variant == userdebug ]] || fail "LINEAGE_VARIANT must be user or userdebug"

# Files of ours that each stage uses. A change in them makes the stage run again.
inputs() {
  case $1 in
    sources) echo manifest/graphene.env manifest/infiniti.xml ;;
    verify) echo manifest/graphene.env manifest/infiniti.xml manifest/verify.py ;;
    emulator) echo manifest/graphene.env scripts/emulator_test.sh ;;
    kernel-*) echo kernel/build_full.sh kernel/sources.json kernel scripts/check_modules.py scripts/elf64.py ;;
    system) echo device/apply.sh device/lint_overlays.py device/lint_modules.py device patches hosts ;;
    lineage-sources) echo scripts/lineage_sources.xml scripts/lineage_vendor.xml ;;
    lineage-system) echo device/apply.sh device patches manifest/infiniti.xml ;;
    sign | lineage-sign) echo scripts/sign.sh scripts/sign_inside.sh scripts/sign_args.py scripts/check_keys.sh scripts/check_swap.sh \
      scripts/check_place.sh scripts/find_keys.py scripts/openssl_guard.sh ;;
    check | lineage-check) echo scripts/check_release.py scripts/check_avb.py scripts/check_boot.py scripts/check_built.py scripts/check_images.py \
      scripts/check_modules.py scripts/check_ota.py scripts/check_report.py scripts/check_system.py scripts/sparse.py scripts/elf64.py scripts/stock_baseline.json scripts/public_test_keys.json ;;
  esac
}

# Earlier stages whose results a stage uses.
needs() {
  case $1 in
    verify | emulator) echo sources ;;
    system) echo verify kernel-C ;;
    sign) echo system ;;
    check) echo sign kernel-C ;;
    lineage-system) echo lineage-sources ;;
    lineage-sign) echo lineage-system ;;
    lineage-check) echo lineage-sign ;;
  esac
}

fingerprint() {
  local files need
  read -ra files < <(inputs "$1" | tr '\n' ' ')
  {
    (cd "$repo" && find "${files[@]}" -type f -not -name '*.pyc' -print0 | LC_ALL=C sort -z | xargs -0 openssl dgst -sha256 -r)
    [[ $1 != lineage-system && $1 != lineage-check ]] || echo "$variant"
    [[ -z $no_ads || ( $1 != system && $1 != check ) ]] || echo "no ad list"
    for need in $(needs "$1"); do cat "$work/state/$need" 2>/dev/null || echo "$need not done"; done
  } | openssl dgst -sha256 -r | cut -d' ' -f1
}

check_inputs() {
  local stage file seen=" " missing=0
  for stage in "${stages[@]}"; do
    for file in $(inputs "$stage"); do
      [[ $seen != *" $file "* ]] || continue
      seen+="$file "
      if [[ ! -e $repo/$file ]] || [[ -d $repo/$file && -z $(find "$repo/$file" -type f | head -1) ]]; then
        echo "$stage: $file is missing"
        missing=1
      elif [[ $file == *.sh ]]; then
        bash -n "$repo/$file" || missing=1
      fi
    done
  done
  # shellcheck disable=SC2086
  (cd "$repo" && python3 - $seen) <<'X' || missing=1
import ast, json, pathlib, sys
import xml.etree.ElementTree as ET
readers = {".py": ast.parse, ".json": json.loads, ".xml": ET.fromstring}
bad = 0
for path in map(pathlib.Path, sys.argv[1:]):
    if path.suffix in readers and path.is_file():
        try:
            readers[path.suffix](path.read_bytes())
        except (SyntaxError, ValueError) as error:
            print(f"{path} is broken: {error}")
            bad = 1
sys.exit(bad)
X
  if [[ -z $lineage && -f $repo/manifest/graphene.env ]]; then
    grep -qE '^GRAPHENE_TAG=[0-9]{10}$' "$repo/manifest/graphene.env" || { echo "sources: GRAPHENE_TAG is not set properly"; missing=1; }
    grep -qE '^GRAPHENE_MANIFEST_COMMIT=[0-9a-f]{40}$' "$repo/manifest/graphene.env" || { echo "sources: GRAPHENE_MANIFEST_COMMIT is not set properly"; missing=1; }
  fi
  return $missing
}

value() { sed -n "s/^$1=//p" "$repo/manifest/graphene.env"; }

run_sources() {
  local tag commit
  tag=$(value GRAPHENE_TAG)
  commit=$(value GRAPHENE_MANIFEST_COMMIT)
  mkdir -p "$src"
  cd "$src"
  repo init -u https://github.com/GrapheneOS/platform_manifest.git -b "refs/tags/$tag" --depth=1 --no-clone-bundle
  [[ $(git -C .repo/manifests rev-parse HEAD) == "$commit" ]] || fail "The GrapheneOS source list is not the expected version"
  mkdir -p .repo/local_manifests
  cp "$repo/manifest/infiniti.xml" .repo/local_manifests/
  git lfs install --skip-repo
  repo sync -c -j8 --no-tags --no-clone-bundle --fail-fast --retry-fetches=3
}

run_verify() {
  git -C "$src/.repo/manifests" fetch -q origin "refs/tags/$(value GRAPHENE_TAG):refs/tags/$(value GRAPHENE_TAG)"
  python3 "$repo/manifest/verify.py" tag "$src/.repo/manifests"
  python3 "$repo/manifest/verify.py" paths "$src/.repo/manifests"
  python3 "$repo/manifest/verify.py" commits
  check_versions
}

# Every checkout must be exactly the listed version.
check_versions() {
  cd "$src"
  repo forall -c 'test "$(git rev-parse HEAD)" = "$(git rev-parse "$REPO_LREV^{commit}")" || { echo "$REPO_PATH differs" >&2; exit 1; }'
}

# Below 60 GiB of memory, allow one job for every 4 GiB. BUILD_JOBS overrides this.
jobs() {
  local threads memory
  threads=$(getconf _NPROCESSORS_ONLN)
  memory=$(awk '/^MemTotal:/ {print int($2 / 1048576)}' "${MEMINFO:-/proc/meminfo}" 2>/dev/null || true)
  if [[ -n ${BUILD_JOBS:-} ]]; then
    echo "$BUILD_JOBS"
  elif ((${memory:-60} < 60 && memory / 4 < threads)); then
    echo $((memory / 4 > 0 ? memory / 4 : 1))
  else
    echo "$threads"
  fi
}

# The Android build tools do not work with bash's strict settings, so each step is checked by hand.
android() {
  (
    set +eu +o pipefail
    cd "$src" || exit 1
    source build/envsetup.sh >/dev/null
    lunch "$1" || exit 1
    shift
    "$@"
  )
}

run_emulator() {
  # Reading the whole project needs the most memory in one go, so find out early.
  android sdk_phone64_x86_64-cur-user m "-j$(jobs)" nothing || fail "Could not prepare the build. 'Killed' in this log means not enough memory"
  android sdk_phone64_x86_64-cur-user m "-j$(jobs)"
  android sdk_phone64_x86_64-cur-user bash "$repo/scripts/emulator_test.sh"
}

run_kernel() {
  local file missing=0 option= made=$work/kernel-src-$1 from
  # What decides the kernel: its source code and the build command. Collecting an old build after a change here would give a kernel without the change.
  from=$(cd "$repo/kernel" && find patches sources.json fetch.py apply.sh build_full.sh -type f -print0 | LC_ALL=C sort -z | xargs -0 openssl dgst -sha256 -r)
  if [[ $collect && -f $made/built && $(<"$made/built") == "$1" ]]; then
    [[ -f $made.inputs && $(<"$made.inputs") == "$from" ]] ||
      fail "The kernel's patches or sources are not the ones this kernel was built from. Run this without --collect-kernel to build it again"
    option=--collect
  else
    rm -f "$made/built" # first, so that the new inputs never describe an old build
    echo "$from" > "$made.inputs"
  fi
  bash "$repo/kernel/build_full.sh" "$1" "$made" "$work/kernel-$1" $option
  for file in Image dtbo.img dtb include kernel.release Module.symvers modules system_dlkm.modules.blocklist \
    modules.load.{system_dlkm,vendor_dlkm,vendor_boot,recovery}; do
    [[ -e $work/kernel-$1/$file ]] || { echo "kernel/build_full.sh did not produce $file"; missing=1; }
  done
  ((missing == 0)) || fail "The kernel build is incomplete"
  python3 "$repo/scripts/check_modules.py" "$work/kernel-$1"
}

# The list is GrapheneOS's hosts file with names added. apply.sh refuses files it did not write, so keep its version to put back.
remove_ad_list() {
  mv "$src/system/core/rootdir/etc/hosts" "$work/hosts-with-ad-list"
  git -C "$src/system/core" checkout -q -- rootdir/etc/hosts
}

restore_ad_list() {
  [[ ! -e $work/hosts-with-ad-list ]] || mv "$work/hosts-with-ad-list" "$src/system/core/rootdir/etc/hosts"
}

run_system() {
  restore_ad_list
  bash "$repo/device/apply.sh" "$src" "$work/kernel-C"
  python3 "$repo/device/lint_overlays.py" "$src"
  python3 "$repo/device/lint_modules.py" "$src"
  [[ -z $no_ads ]] || remove_ad_list
  package infiniti infiniti-cur-user "$work/unsigned"
  echo "$BUILD_NUMBER $ad_list" > "$work/last_build"
}

# The phone and the reports must be able to tell a build with the ad list from one without.
check_build_number() {
  local number list
  [[ -s $work/last_build && -s $work/build_number ]] || return 0
  read -r number list < "$work/last_build"
  [[ $list == "$ad_list" || $number != "$(<"$work/build_number")" ]] ||
    fail "The last build was $list the ad list and this one is $ad_list it, but both would be number $number. Delete $work/build_number and run this again"
}

# package PRODUCT LUNCH_TARGET OUTPUT_DIR
package() {
  # Always higher than the last one, even on the same day.
  if [[ ! -s $work/build_number ]]; then
    read -r last _ < <(cat "$work/last_build" 2>/dev/null) || last=0
    number=$(date -u +%Y%m%d00)
    echo "$((number > last ? number : last + 1))" > "$work/build_number"
  fi
  BUILD_NUMBER=$(<"$work/build_number")
  export BUILD_NUMBER
  android "$2" m "-j$(jobs)" target-files-package otatools-package
  mkdir -p "$3"
  cp "$src"/out/target/product/infiniti/obj/PACKAGING/target_files_intermediates/"$1"*target_files.zip "$3/target_files.zip"
  cp "$src"/out/host/linux-x86/obj/ETC/otatools-package*/otatools-package* "$3/otatools.zip"
}

run_lineage-sources() {
  mkdir -p "$src"
  cd "$src"
  repo init -u https://github.com/LineageOS/android.git -b lineage-24.0 --depth=1 --git-lfs --no-clone-bundle
  # The exact versions in LineageOS's 23 December 2026 build.
  cp "$repo/scripts/lineage_sources.xml" .repo/manifests/pinned.xml
  repo init -m pinned.xml
  mkdir -p .repo/local_manifests
  cp "$repo/scripts/lineage_vendor.xml" .repo/local_manifests/
  repo sync -c -j8 --no-tags --no-clone-bundle --fail-fast --retry-fetches=3
  check_versions
}

without() {
  grep -v -e "$1" "$2" > "$2.new" || fail "$2 is not as expected"
  ! cmp -s "$2" "$2.new" || fail "$2 has no $1"
  mv "$2.new" "$2"
}

run_lineage-system() {
  git -C "$src/$common" checkout -q -- BoardConfigCommon.mk
  git -C "$src/vendor/lineage" checkout -q -- config/common.mk
  # Never package firmware such as abl and xbl, and keep verification on.
  bash "$repo/device/apply.sh" --firmware-only "$src"
  without '--flags 3' "$src/$common/BoardConfigCommon.mk"
  # Otherwise recovery would also accept LineageOS's official installer, which writes abl and xbl.
  without 'product/security/lineage$' "$src/vendor/lineage/config/common.mk"
  package lineage_infiniti "lineage_infiniti-cp2a-$variant" "$work/lineage-unsigned"
}

run_sign() { sign_files unsigned signed report.json; }
run_lineage-sign() { sign_files lineage-unsigned lineage-signed lineage-report.json; }

sign_files() {
  # The old report is about older files, so it must not outlive them, even if signing fails.
  rm -f "$work/$3"
  source "$repo/scripts/check_swap.sh"
  [[ -n ${KEY_PASSPHRASE:-} ]] || { read -rsp "Key passphrase: " KEY_PASSPHRASE; echo; export KEY_PASSPHRASE; }
  bash "$repo/scripts/check_keys.sh" "$keys"
  set_aside "$work/$2"
  bash "$repo/scripts/sign.sh" "$work/$1" "$keys" "$work/$2"
}

run_check() {
  set_aside "$work/unpacked"
  mkdir "$work/unpacked"
  rm -f "$work/report.json"
  unzip -q "$work/signed/target_files.zip" -d "$work/unpacked"
  python3 "$repo/scripts/check_release.py" "$work/unpacked" "$work/signed" --keys "$keys" \
    --avbtool "$src/external/avb/avbtool.py" --kernel "$work/kernel-C" --source "$src" --module-lists "$src/$common" --report "$work/report.json" ${no_ads:+--no-ad-list}
}

run_lineage-check() {
  set_aside "$work/lineage-unpacked"
  mkdir "$work/lineage-unpacked"
  unzip -q "$work/lineage-signed/target_files.zip" -d "$work/lineage-unpacked"
  rm -f "$work/lineage-report.json"
  python3 "$repo/scripts/check_release.py" "$work/lineage-unpacked" "$work/lineage-signed" --keys "$keys" --lineage "$variant" \
    --avbtool "$src/external/avb/avbtool.py" --module-lists "$src/$common" --report "$work/lineage-report.json"
}

# Keep one older copy instead of deleting results.
set_aside() {
  [[ -e $1 ]] || return 0
  rm -rf "${1:?}.old"
  mv "$1" "$1.old"
}

source "$repo/scripts/check_place.sh"
keys_apart "$keys" "$repo" "$work"
check_inputs || fail "Some inputs are missing or broken"
if [[ $dry ]]; then
  for stage in "${stages[@]}"; do
    [[ -f $work/state/$stage && $(<"$work/state/$stage") == "$(fingerprint "$stage")" ]] && echo "$stage: done" || echo "$stage: would run"
    [[ $stage != "$until" ]] || break
  done
  exit
fi

if [[ -z ${BUILD_LOCKED:-} ]]; then
  export BUILD_LOCKED=1
  exec python3 "$repo/scripts/with_lock.py" "${BUILD_LOCK:-$HOME/.infiniti-build.lock}" bash "$0" "${original[@]}"
fi

[[ $(uname -sm) == "Linux x86_64" || -n ${BUILD_TEST:-} ]] || fail "Run this on the PC, inside the container"
mkdir -p "$work/state" "$work/logs"
work=$(cd "$work" && pwd)
src=$work/$tree
for stage in "${stages[@]}"; do
  print=$(fingerprint "$stage")
  if [[ -f $work/state/$stage && $(<"$work/state/$stage") == "$print" ]]; then
    echo "$stage: already done"
  else
    [[ $stage != system ]] || check_build_number
    rm -f "$work/state/$stage"
    echo "$stage: started, log in $work/logs/$stage.log"
    case $stage in
      sign | lineage-sign) "run_$stage" ;; # needs the keyboard for the passphrase
      kernel-*) (run_kernel "${stage#kernel-}") > "$work/logs/$stage.log" 2>&1 ;;
      *) ("run_$stage") > "$work/logs/$stage.log" 2>&1 ;;
    esac
    echo "$print" > "$work/state/$stage"
    # Whatever uses this result must run again, even if the inputs look the same as before.
    for later in "${stages[@]}"; do
      [[ " $(needs "$later") " != *" $stage "* ]] || rm -f "$work/state/$later"
    done
    echo "$stage: finished"
  fi
  [[ $stage != "$until" ]] || break
done
