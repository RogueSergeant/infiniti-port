#!/usr/bin/env bash
# Prove that a copy of the keys is complete, undamaged, encrypted, and opens with your passphrase. Changes nothing.
# Usage: check_keys.sh KEYS_DIR
set -euo pipefail

source "$(dirname "$0")/check_swap.sh"
cd "${1:?Usage: check_keys.sh KEYS_DIR}"
names=(bluetooth gmscompat_lib media networkstack nfc platform releasekey sdk_sandbox shared)
fail() { echo "$*" >&2; exit 1; }

[[ -n ${KEY_PASSPHRASE:-} ]] || { read -rsp "Key passphrase: " KEY_PASSPHRASE; echo; }
export KEY_PASSPHRASE
exec < /dev/null # see make_keys.sh
while read -r sum file; do
  file=${file#\*}
  [[ -f $file && $(openssl dgst -sha256 -r "$file" | cut -d' ' -f1) == "$sum" ]] || fail "$file is missing or damaged"
done < SHA256SUMS

public() { openssl pkey "$@" -passin env:KEY_PASSPHRASE -pubout 2>/dev/null; }
for name in "${names[@]}"; do
  [[ -f $name.pk8 && -f $name.x509.pem ]] || fail "$name is missing"
  ! openssl pkcs8 -inform DER -in "$name.pk8" -nocrypt -out /dev/null 2>/dev/null || fail "$name is not encrypted"
  key=$(public -inform DER -in "$name.pk8") || fail "wrong passphrase for $name"
  [[ $key == "$(openssl x509 -in "$name.x509.pem" -pubkey -noout)" ]] || fail "$name does not match its certificate"
done
grep -q "BEGIN ENCRYPTED PRIVATE" avb.pem || fail "avb.pem is not encrypted"
[[ $(public -in avb.pem) == "$(cat avb_public.pem)" ]] || fail "avb.pem does not open or does not match"
echo "Keys OK"
