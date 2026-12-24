#!/usr/bin/env bash
# Runs inside the container started by sign.sh. Unlocked keys exist only in memory and vanish with the container.
set -euo pipefail
umask 077

fail() { echo "$*" >&2; exit 1; }
[[ $(ls /sys/class/net) == lo ]] || fail "This container has network access, refusing to unlock the keys"
read -r KEY_PASSPHRASE
export KEY_PASSPHRASE
open=/dev/shm/keys
mkdir "$open"

cp /keys/*.x509.pem /keys/avb_pkmd.bin "$open"
for key in /keys/*.pk8; do
  openssl pkcs8 -inform DER -in "$key" -passin env:KEY_PASSPHRASE |
    openssl pkcs8 -topk8 -nocrypt -outform DER -out "$open/$(basename "$key")" || fail "Wrong passphrase"
done
openssl pkcs8 -topk8 -in /keys/avb.pem -passin env:KEY_PASSPHRASE -nocrypt -out "$open/avb.pem"
unset KEY_PASSPHRASE

umask 022
mkdir /work/otatools
unzip -q /build/otatools.zip -d /work/otatools
cd /work/otatools
export PATH=$PWD/bin:$PATH
python3 /scripts/sign_args.py /build/target_files.zip "$open" > /work/args
mapfile -t args < /work/args
sign_target_files_apks "${args[@]}" /build/target_files.zip /out/target_files.zip
ota_from_target_files -k "$open/releasekey" /out/target_files.zip /out/ota.zip
img_from_target_files /out/target_files.zip /out/images.zip
