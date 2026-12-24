#!/usr/bin/env bash
# Is this PC able to do the build? Changes nothing except one temporary folder in WORK_DIR, removed at once.
# Usage: check_host.sh WORK_DIR [FREE_GB]   FREE_GB is 400 unless given. Run it on Bazzite, then again inside the container.
set -uo pipefail

work=${1:?Usage: check_host.sh WORK_DIR [FREE_GB]}
need=${2:-400}
meminfo=${MEMINFO:-/proc/meminfo}
kvm=${KVM_DEVICE:-/dev/kvm}
container_mark=${CONTAINER_MARK:-/run/.containerenv}
failed=0

ok() { echo "OK    $*"; }
warn() { echo "WARN  $*"; }
bad() { echo "FAIL  $*"; failed=1; }

[[ -d $work ]] || { bad "$work does not exist"; exit 1; }

[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] && ok "64-bit Intel/AMD Linux" || bad "needs 64-bit Intel/AMD Linux, this is $(uname -sm)"

threads=$(nproc)
((threads >= 8)) && ok "$threads processor threads" || bad "$threads processor threads, needs 8"

# A 32 GB machine shows a little less, because some is reserved.
memory=$(awk '/^MemTotal:/ {print int($2 / 1048576)}' "$meminfo")
((${memory:-0} >= 30)) && ok "$memory GiB memory" || bad "${memory:-0} GiB memory, needs a 32 GB machine"
swap=$(awk '/^SwapTotal:/ {print int($2 / 1048576)}' "$meminfo")
((${memory:-0} >= 60)) || warn "Android 17 may need over 55 GiB at once, this PC has ${memory:-0} GiB plus ${swap:-0} GiB of swap"

free=$(df -Pk "$work" | awk 'NR == 2 {print int($4 * 1024 / 1000000000)}')
((${free:-0} >= need)) && ok "$free GB free" || bad "${free:-0} GB free in $work, needs $need GB"

read -r device type < <(findmnt -nro SOURCE,FSTYPE -T "$work")
device=${device%%\[*}
case $type in
  ext4 | btrfs | xfs) ok "$type drive" ;;
  *) bad "drive type is ${type:-unknown}, needs ext4, btrfs or xfs" ;;
esac
case $(lsblk -ndo ROTA "$device" 2>/dev/null | tr -d ' ') in
  0) ok "SSD" ;;
  1) bad "$work is on a spinning hard drive, needs an SSD" ;;
  *) warn "could not tell whether $work is on an SSD" ;;
esac

if probe=$(mktemp -d "$work/.check_host.XXXXXX"); then
  touch "$probe/a" "$probe/A"
  [[ $(ls "$probe" | wc -l) -eq 2 ]] && ok "file names are case-sensitive" || bad "file names are not case-sensitive"
  rm -f "${probe:?}/a" "${probe:?}/A"
  rmdir "$probe"
else
  bad "cannot write to $work"
fi
[[ $work != *' '* ]] || bad "the path must not contain spaces"

if [[ -r $kvm && -w $kvm ]]; then ok "KVM (fast emulator)"; else bad "no access to $kvm: turn on virtualisation in the BIOS"; fi

if [[ -e $container_mark ]]; then
  ok "running inside the container"
  unshare -Ur true 2>/dev/null && ok "build sandbox available" || warn "build sandbox unavailable, the build runs without it"
else
  command -v podman >/dev/null && command -v distrobox >/dev/null && ok "podman and distrobox" || bad "podman or distrobox is missing"
  warn "run this again inside the container"
fi

for url in https://github.com https://android.googlesource.com https://storage.googleapis.com/git-repo-downloads/repo; do
  curl -fsS -o /dev/null --max-time 20 "$url" 2>/dev/null && ok "reached $url" || bad "cannot reach $url"
done

exit $failed
