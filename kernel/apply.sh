#!/usr/bin/env bash
# Usage: apply.sh KERNEL_TREE STAGE...
# Apply each stage's patches exactly: no fuzz, no moved hunks. Stop on any problem.
set -euo pipefail

patches=${PATCHES:-$(cd "$(dirname "$0")" && pwd)/patches}
fail() { echo "apply.sh: $*" >&2; exit 1; }

[ $# -ge 2 ] || fail "usage: apply.sh KERNEL_TREE STAGE..."
tree=$1
shift
[ "$(git -C "$tree" rev-parse HEAD)" = "$(cat "$patches/base")" ] || fail "tree is not at the pinned commit"
[ -z "$(git -C "$tree" status --porcelain)" ] || fail "tree has local changes"

for stage in "$@"; do
  [ -f "$patches/$stage/series" ] || fail "no such stage: $stage"
  listed=$(LC_ALL=C sort "$patches/$stage/series")
  present=$(cd "$patches/$stage" && printf '%s\n' *.patch | LC_ALL=C sort)
  [ "$listed" = "$present" ] || fail "$stage/series does not match its patch files"
  while read -r name; do
    log=$(LC_ALL=C git -C "$tree" apply --index --verbose "$patches/$stage/$name" 2>&1) || fail "$stage/$name does not apply
$log"
    case "$log" in *offset*|*fuzz*|*Reject*|*Skipped*) fail "$stage/$name did not apply exactly
$log" ;; esac
    echo "$stage/$name"
  done < "$patches/$stage/series"
  got=$(git -C "$tree" write-tree)
  [ "$got" = "$(cat "$patches/$stage/tree")" ] || fail "$stage gave tree $got, not the reviewed one"
done
