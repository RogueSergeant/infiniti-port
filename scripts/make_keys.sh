#!/usr/bin/env bash
# Create this port's signing keys, encrypted with a passphrase. Based on GrapheneOS script/generate-keys.
# Usage: make_keys.sh NEW_KEYS_DIR AVBTOOL   (asks for the passphrase, or reads KEY_PASSPHRASE)
# Unencrypted private keys are never written to disk.
set -euo pipefail
umask 077

keys=${1:?Usage: make_keys.sh NEW_KEYS_DIR AVBTOOL}
avbtool=$(realpath "${2:?Usage: make_keys.sh NEW_KEYS_DIR AVBTOOL}")
names=(bluetooth gmscompat_lib media networkstack nfc platform releasekey sdk_sandbox shared)

source "$(dirname "${BASH_SOURCE[0]}")/check_swap.sh"
[[ ! -e $keys ]] || { echo "$keys already exists, refusing to touch it" >&2; exit 1; }
if [[ -z ${KEY_PASSPHRASE:-} ]]; then
  read -rsp "New key passphrase: " KEY_PASSPHRASE; echo
  read -rsp "Same again: " again; echo
  [[ $KEY_PASSPHRASE == "$again" ]] || { echo "They do not match" >&2; exit 1; }
fi
((${#KEY_PASSPHRASE} >= 16)) || { echo "Use at least 16 characters" >&2; exit 1; }
export KEY_PASSPHRASE

mkdir -p "$(dirname "$keys")"
part=$(mktemp -d "$keys.unfinished.XXXXXX")
trap 'rm -rf "${part:?}"' EXIT
for name in "${names[@]}"; do
  openssl genrsa 4096 2>/dev/null |
    openssl pkcs8 -topk8 -scrypt -outform DER -passout env:KEY_PASSPHRASE -out "$part/$name.pk8"
  openssl req -new -x509 -sha256 -days 10000 -subj "/CN=infiniti-port/" -keyform DER -key "$part/$name.pk8" \
    -passin env:KEY_PASSPHRASE -out "$part/$name.x509.pem"
done
openssl genrsa 4096 2>/dev/null | openssl pkcs8 -topk8 -scrypt -passout env:KEY_PASSPHRASE -out "$part/avb.pem"
openssl pkey -in "$part/avb.pem" -passin env:KEY_PASSPHRASE -pubout -out "$part/avb_public.pem"
python3 "$avbtool" extract_public_key --key "$part/avb_public.pem" --output "$part/avb_pkmd.bin"
sums=$(cd "$part" && openssl dgst -sha256 -r ./*)
echo "$sums" > "$part/SHA256SUMS"
mv "$part" "$keys"
trap - EXIT
echo "Keys are in $keys. Make two offline copies now, then run check_keys.sh on each copy."
