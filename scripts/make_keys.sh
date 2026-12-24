#!/usr/bin/env bash
# Create this port's signing keys, encrypted with a passphrase. Based on GrapheneOS script/generate-keys.
# Usage: make_keys.sh NEW_KEYS_DIR WORK_DIR   (asks for the passphrase, or reads KEY_PASSPHRASE)
# WORK_DIR must hold the downloaded source code. NEW_KEYS_DIR must be outside it and outside this project.
# Unencrypted private keys are never written to disk.
set -euo pipefail
umask 077

usage="Usage: make_keys.sh NEW_KEYS_DIR WORK_DIR"
here=$(cd "$(dirname "$0")" && pwd)
keys=${1:?$usage}
work=$(realpath "${2:?$usage}")
avbtool=$work/grapheneos/external/avb/avbtool.py
names=(bluetooth gmscompat_lib media networkstack nfc platform releasekey sdk_sandbox shared)

# An earlier version let Android's update tool write the release key to the drive. Never make real keys without the protection.
for need in "find_keys.py" "openssl_guard.sh" "--payload_signer openssl"; do
  grep -q -e "$need" "$here/sign_inside.sh" || { echo "sign_inside.sh lacks the protection against leaking keys ($need). Do not make keys" >&2; exit 1; }
done
[[ -s $here/find_keys.py && -s $here/openssl_guard.sh ]] || { echo "The key leak protection is missing. Do not make keys" >&2; exit 1; }
[[ -s $avbtool ]] || { echo "$avbtool is missing. Run the sources stage first" >&2; exit 1; }
source "$here/check_place.sh"
source "$here/check_swap.sh"
keys_apart "$keys" "$(dirname "$here")" "$work"
[[ ! -e $keys && ! -L $keys ]] || { echo "$keys already exists, refusing to touch it" >&2; exit 1; }
if [[ -z ${KEY_PASSPHRASE:-} ]]; then
  read -rsp "New key passphrase: " KEY_PASSPHRASE; echo
  read -rsp "Same again: " again; echo
  [[ $KEY_PASSPHRASE == "$again" ]] || { echo "They do not match" >&2; exit 1; }
fi
((${#KEY_PASSPHRASE} >= 16)) || { echo "Use at least 16 characters" >&2; exit 1; }
export KEY_PASSPHRASE
exec < /dev/null # OpenSSL 4 looks at the keyboard input even when it has the passphrase, and can fail there

mkdir -p "$(dirname "$keys")"
part=$(mktemp -d "$keys.unfinished.XXXXXX")
trap 'rm -rf "${part:?}"' EXIT
kept="No keys were kept. Run this again"
new_key() { openssl genrsa 4096 | openssl pkcs8 -topk8 -scrypt -passout env:KEY_PASSPHRASE "$@"; }
step() {
  local name=$1
  shift
  "$@" 2> "$part/errors" || { cat "$part/errors" >&2; echo "Making the $name key failed. $kept" >&2; exit 1; }
}
for name in "${names[@]}"; do
  step "$name" new_key -outform DER -out "$part/$name.pk8"
  step "$name" openssl req -new -x509 -sha256 -days 10000 -subj "/CN=infiniti-port/" -keyform DER -key "$part/$name.pk8" \
    -passin env:KEY_PASSPHRASE -out "$part/$name.x509.pem"
done
step avb new_key -out "$part/avb.pem"
step avb openssl pkey -in "$part/avb.pem" -passin env:KEY_PASSPHRASE -pubout -out "$part/avb_public.pem"
step avb python3 "$avbtool" extract_public_key --key "$part/avb_public.pem" --output "$part/avb_pkmd.bin"
rm "$part/errors"
sums=$(cd "$part" && openssl dgst -sha256 -r ./*)
echo "$sums" > "$part/SHA256SUMS"
bash "$here/check_keys.sh" "$part" > /dev/null || { echo "The new keys do not work. $kept" >&2; exit 1; }
mv "$part" "$keys"
trap - EXIT
echo "Keys are in $keys. Make two offline copies now, then run check_keys.sh on each copy."
