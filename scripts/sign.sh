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
mkdir -p "$(dirname "$out")"
shopt -s nullglob
last=("$out".unfinished.*)
leaks=$(dirname "$build")/leaked-keys.txt

# A public fingerprint and name for each key. They hold no secret.
ids=
for file in "$keys"/*.x509.pem "$keys/avb_public.pem"; do
  name=$(basename "$file")
  name=${name%.x509.pem}
  name=${name%_public.pem}
  if [[ $file == *.x509.pem ]]; then
    public=$(openssl x509 -in "$file" -pubkey -noout 2>/dev/null)
  else
    public=$(openssl pkey -pubin -in "$file" -pubout 2>/dev/null)
  fi || { echo "cannot read the public part of $name" >&2; exit 1; }
  ids+="$(openssl dgst -sha256 -r <<< "$public" | cut -d' ' -f1) $name"$'\n'
done

# remember_leaks RUN_FOLDER: keep the fingerprints of keys that a search found, using the keys that run had.
remember_leaks() {
  local name
  [[ -s $1/work/leaked ]] || return 0
  while read -r name; do
    (if [[ -s $1/ids ]]; then cat "$1/ids"; else echo "$ids"; fi) | awk -v name="$name" '$2 == name {print $1}' >> "$leaks"
  done < <(sort -u "$1/work/leaked")
}

refuse_leaked() {
  local names
  [[ -s $leaks ]] || return 0
  names=$(awk 'NR == FNR {bad[$1]; next} $1 in bad {printf " %s", $2}' "$leaks" - <<< "$ids")
  [[ -z $names ]] || { echo "An unlocked key reached the drive:$names. Do not use these keys again: make new ones" >&2; return 1; }
}

for folder in ${last[@]+"${last[@]}"}; do
  remember_leaks "$folder"
done
refuse_leaked || exit 1
[[ -n ${KEY_PASSPHRASE:-} ]] || { read -rsp "Key passphrase: " KEY_PASSPHRASE; echo; }

if ((${#last[@]})); then
  echo "The last signing was interrupted. Searching what it left behind for leaked keys first" >&2
fi
part=$(realpath "$(mktemp -d "$out.unfinished.XXXXXX")")
# sign_inside.sh marks when it has unlocked the keys, and when it has searched everything for them.
finish() {
  remember_leaks "$part"
  refuse_leaked || true
  if [[ -e $part/work/started && ! -e $part/work/searched ]]; then
    echo "Signing was interrupted before the search for leaked keys was done. The next run will search $part first" >&2
  else
    rm -rf "${part:?}"
  fi
}
trap finish EXIT
mkdir "$part/work" "$part/signed"
echo "$ids" > "$part/ids"
old=()
for folder in ${last[@]+"${last[@]}"}; do
  old+=(-v "$(realpath "$folder"):/last/${folder##*.}:ro")
done
# The passphrase goes in on standard input, so it is not in any command line or container setting.
# No container log and no crash dumps: both would be written to the drive.
code=0
printf '%s\n' "$KEY_PASSPHRASE" | "${engine[@]}" run --rm -i --network none --read-only --security-opt label=disable \
  --cap-drop all --log-driver none --ulimit core=0:0 "${user[@]}" --shm-size 64m --tmpfs /tmp:exec,mode=1777 -e HOME=/tmp -e TMPDIR=/work \
  -v "$here:/scripts:ro" -v "$build:/build:ro" -v "$keys:/keys:ro" -v "$part/work:/work" -v "$part/signed:/out" \
  ${old[@]+"${old[@]}"} "$image" bash /scripts/sign_inside.sh || code=$?
[[ ! -e $part/work/last-searched ]] || rm -rf ${last[@]+"${last[@]}"}
((code == 0)) || exit "$code"
mv "$part/signed" "$out"
echo "Signed files are in $out"
