# Unlocked keys sit in memory. A crash dump or swap could write them to the drive. zram stays in memory, so it is fine.
ulimit -c 0
if [[ -r ${SWAPS:-/proc/swaps} && -z ${DISK_SWAP_ENCRYPTED:-} ]] && tail -n +2 "${SWAPS:-/proc/swaps}" | grep -qv '^/dev/zram'; then
  echo "Swap on the drive is in use. Turn it off before using the keys, or set DISK_SWAP_ENCRYPTED=1 if it is encrypted" >&2
  exit 1
fi
