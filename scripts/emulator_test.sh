#!/usr/bin/env bash
# Start the freshly built emulator without a window and wait for Android to finish starting.
# Run by build.sh with the Android build tools loaded. Only ever talks to the emulator, never to a phone.
set -euo pipefail

device=emulator-5582
limit=${EMULATOR_TIMEOUT:-900}
emulator -port 5582 -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
for ((waited = 0; waited < limit; waited += 5)); do
  kill -0 "$pid" 2>/dev/null || { echo "The emulator stopped" >&2; exit 1; }
  if [[ $(adb -s "$device" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r') == 1 ]]; then
    [[ $(adb -s "$device" shell getenforce | tr -d '\r') == Enforcing ]] || { echo "SELinux is not enforcing" >&2; exit 1; }
    echo "The emulator started after about $waited seconds"
    exit
  fi
  sleep 5
done
echo "The emulator did not start within $limit seconds" >&2
exit 1
