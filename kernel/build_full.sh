#!/usr/bin/env bash
# Usage: build_full.sh A|B|C WORK_DIR OUT_DIR [--dry-run|--collect]
# Build LineageOS's whole canoe_perf kernel: Image, every driver and device trees.
# UNPROVEN: the Bazel build has finished once, but this script has not yet run to the end. See kernel/NOTES.md.
# --dry-run only checks the inputs: host, pinned commits and patches.
# --collect skips fetching and building, and only collects what the last finished build left in WORK_DIR.
# TRIM=1 saves disk by leaving out compilers the build should not need.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "build_full.sh: $*" >&2; exit 1; }

[ $# -ge 3 ] && [ $# -le 4 ] || fail "usage: build_full.sh A|B|C WORK_DIR OUT_DIR [--dry-run|--collect]"
case $1 in
  A) stages=() ;;
  B) stages=(01-flags) ;;
  C) stages=(01-flags 02-va48) ;;
  *) fail "unknown stage: $1" ;;
esac
option=${4:-}
case $option in ""|--dry-run|--collect) ;; *) fail "unknown option: $option" ;; esac
[ "$(uname -sm)" = "Linux x86_64" ] || fail "needs x86-64 Linux"
for tool in git python3 curl; do command -v "$tool" > /dev/null || fail "$tool is not installed"; done
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || fail "needs Python 3.12 or newer"

mkdir -p "$2" "$3"
top=$(realpath "$2")
work=$top/kernel
out=$(realpath "$3")
mkdir -p "$work"
[ -z "$(ls -A "$out")" ] || [ -f "$out/.build_full" ] || fail "$out has files this script did not make"
case "$out/" in "$top"/*) fail "OUT_DIR must be outside WORK_DIR" ;; esac

if [ "$option" = --dry-run ]; then
  python3 -I "$here/fetch.py" "$work" check
  check=$(mktemp -d)
  trap 'rm -rf "$check"' EXIT
  python3 -I "$here/fetch.py" "$check" common
  [ ${#stages[@]} -eq 0 ] || "$here/apply.sh" "$check/common" "${stages[@]}"
  python3 -I "$here/fetch.py" "$check/lists" lists
  echo "inputs are valid; the full build itself is unproven"
  exit 0
fi

dist=$top/dist
if [ "$option" = --collect ]; then
  [ "$(cat "$top/built" 2> /dev/null)" = "$1" ] || fail "no finished stage $1 build in $top"
else

rm -f "$top/built"
mode=full
[ "${TRIM:-0}" != 1 ] || mode=trimmed
python3 -I "$here/fetch.py" "$work" "$mode"
python3 -I "$here/fetch.py" "$top/lists" lists

if [ ${#stages[@]} -gt 0 ]; then
  "$here/apply.sh" "$work/common" "${stages[@]}"
  # Commit with fixed details, so the version string is clean and repeatable.
  date=$(git -C "$work/common" log -1 --format=%cI)
  GIT_AUTHOR_DATE=$date GIT_COMMITTER_DATE=$date git -C "$work/common" \
    -c user.name=infiniti-port -c user.email=infiniti-port@localhost -c commit.gpgsign=false \
    commit -q --no-verify -m "infiniti-port stage $1"
fi

# Same command as LineageOS's vendor/lineage/build/tasks/kernel.mk.
python3 -I "$here/fetch.py" "$work" manifest > "$top/manifest.xml"
rm -rf "$dist"
(cd "$work" && ./tools/bazel \
  --output_user_root="$top/bazel" --output_root="$top/bazel" \
  run --experimental_convenience_symlinks=ignore --cpu=arm64 \
  --repo_manifest "$work:$top/manifest.xml" --config=stamp \
  --//build/kernel/kleaf:allow_ddk_unsafe_headers \
  //vendor/oneplus/sm8850:canoe_perf_dist -- --destdir="$dist")
echo "$1" > "$top/built"

fi

# LineageOS does not install the core kernel's symbol list, so take it from the build output.
symvers=$(find "$top/bazel" -name sandbox -prune -o -type f -path '*/bin/common/kernel_aarch64/vmlinux.symvers' -print)
[ -z "$symvers" ] || cp -f "${symvers%%$'\n'*}" "$dist/vmlinux.symvers"

# Keep a text record first, so that a failure below still shows what was built.
python3 "$here/record.py" "$dist" "$top/record"
[ -n "$symvers" ] || fail "the build made no vmlinux.symvers"
while read -r copy; do
  cmp "$copy" "$dist/vmlinux.symvers" || fail "the build made different vmlinux.symvers files: $symvers"
done <<< "$symvers"

find "$out" -mindepth 1 -delete
touch "$out/.build_full"
python3 "$here/collect.py" "$dist" "$top/lists" \
  "$work/vendor/oneplus/sm8850-modules/qcom/opensource/audio-kernel/include/uapi/audio" "$out"
