#!/usr/bin/env bash
# Runs inside the container started by sign.sh. Unlocked keys exist only in memory and vanish with the container.
# /work and /out are on the drive. Everything the tools put there is searched for our keys at the end.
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
openssl pkcs8 -inform DER -nocrypt -in "$open/releasekey.pk8" -out "$open/releasekey.pem"

# search MARKER FOLDER...: stop if our keys are in there, or if that cannot be ruled out. The marker means that everything
# was searched, and that any key found was noted. sign.sh deletes nothing without it. It also reads /work/leaked and warns about those keys.
search() {
  local code=0 marker=$1
  shift
  python3 /scripts/find_keys.py "$open" /work/leaked "$@" || code=$?
  if ((code == 0)) || { ((code == 10)) && [[ -s /work/leaked ]]; }; then touch "/work/$marker"; fi
  ((code != 10)) || fail "The search found an unlocked key on the drive. Do not use these keys again: make new ones"
  ((code == 0)) || fail "The search for leaked keys could not finish, so the signed files were not kept. The keys may be fine: do not replace them.
Run signing again. It first searches what this run left behind. If this message comes back, stop and ask for help"
}
finish() {
  local code=$?
  search searched /work /out
  exit "$code"
}
touch /work/started
trap finish EXIT
[[ ! -d /last ]] || search last-searched /last

umask 022
mkdir /work/otatools
unzip -q /build/otatools.zip -d /work/otatools
cd /work/otatools
# The tools put their own bin folder first, so the guard has to be in there.
REAL_OPENSSL=$(command -v openssl)
if [[ -e bin/openssl ]]; then
  mv bin/openssl bin/openssl.real
  REAL_OPENSSL=$PWD/bin/openssl.real
fi
export REAL_OPENSSL
install -m 755 /scripts/openssl_guard.sh bin/openssl
export PATH=$PWD/bin:$PATH
python3 /scripts/sign_args.py /build/target_files.zip "$open" > /work/args
mapfile -t args < /work/args
sign_target_files_apks "${args[@]}" /build/target_files.zip /out/target_files.zip
# Without its own signer, this tool writes the unlocked release key to a temporary file on the drive.
ota_from_target_files -k "$open/releasekey" --payload_signer openssl \
  --payload_signer_args "pkeyutl -sign -inkey $open/releasekey.pem -pkeyopt digest:sha256" \
  --payload_signer_maximum_signature_size 512 /out/target_files.zip /out/ota.zip
img_from_target_files /out/target_files.zip /out/images.zip
