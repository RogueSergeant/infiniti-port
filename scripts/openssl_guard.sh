#!/bin/bash
# Takes the place of openssl while the keys are unlocked. Refuses to write a private key anywhere but memory.
private=
case ${1:-} in pkcs8 | pkey | rsa | dsa | ec | genrsa | genpkey | gendsa | pkcs12) private=1 ;; esac
previous=
for word in "$@"; do
  case $word in -pubin | -pubout | -RSAPublicKey_out) private= ;; esac
done
for word in "$@"; do
  if [[ $previous == -keyout || ( -n $private && $previous == -out ) ]]; then
    case $(realpath -m "$word") in
      /dev/shm/* | /dev/null) ;;
      *) echo "Refused: openssl $1 would write a private key to $word" >&2; exit 1 ;;
    esac
  fi
  previous=$word
done
exec "${REAL_OPENSSL:?}" "$@"
