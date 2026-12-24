#!/usr/bin/env bash
# Sign a finished build in a container that has no network.
# Usage: sign.sh BUILD_DIR KEYS_DIR NEW_OUTPUT_DIR
# BUILD_DIR holds target_files.zip and otatools.zip, and sits directly in WORK_DIR. ENGINE and IMAGE can be overridden.
set -euo pipefail

usage="Usage: sign.sh BUILD_DIR KEYS_DIR NEW_OUTPUT_DIR"
here=$(cd "$(dirname "$0")" && pwd)
build=$(realpath "${1:?$usage}")
keys=$(realpath "${2:?$usage}")
out=${3:?$usage}
image=${IMAGE:-localhost/infiniti-build}
if [[ -n ${ENGINE:-} ]]; then
  engine=("$ENGINE")
elif [[ -e /run/.containerenv ]]; then
  engine=(distrobox-host-exec podman)
else
  engine=(podman)
fi
user=(--user "$(id -u):$(id -g)")
[[ ${engine[*]} != *podman ]] || user+=(--userns=keep-id)

for file in target_files.zip otatools.zip; do
  [[ -s $build/$file ]] || { echo "$build/$file is missing" >&2; exit 1; }
done
[[ ! -e $out ]] || { echo "$out already exists" >&2; exit 1; }
source "$here/check_place.sh"
keys_apart "$keys" "$(dirname "$here")" "$build" "$(dirname "$build")" "$(dirname "$out")"
source "$here/check_swap.sh"
[[ -n ${KEY_PASSPHRASE:-} ]] || { read -rsp "Key passphrase: " KEY_PASSPHRASE; echo; }

mkdir -p "$(dirname "$out")"
part=$(realpath "$(mktemp -d "$out.unfinished.XXXXXX")")
trap 'rm -rf "${part:?}"' EXIT
mkdir "$part/work" "$part/signed"
# The passphrase goes in on standard input, so it is not in any command line or container setting.
# No container log and no crash dumps: both would be written to the drive.
printf '%s\n' "$KEY_PASSPHRASE" | "${engine[@]}" run --rm -i --network none --read-only --security-opt label=disable \
  --cap-drop all --log-driver none --ulimit core=0:0 "${user[@]}" --shm-size 64m --tmpfs /tmp:exec,mode=1777 -e HOME=/tmp -e TMPDIR=/work \
  -v "$here:/scripts:ro" -v "$build:/build:ro" -v "$keys:/keys:ro" -v "$part/work:/work" -v "$part/signed:/out" \
  "$image" bash /scripts/sign_inside.sh
mv "$part/signed" "$out"
echo "Signed files are in $out"
