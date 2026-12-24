#!/usr/bin/env bash
# Create the Ubuntu 24.04 build container. Bazzite itself is not changed: no system packages, no sudo.
# Usage: setup_container.sh WORK_DIR        create (does nothing if it exists)
#        setup_container.sh --remove        delete the container and its image, keeping WORK_DIR
set -euo pipefail

name=infiniti-build
image=localhost/infiniti-build
here=$(cd "$(dirname "$0")" && pwd)

if [[ ${1:-} == --remove ]]; then
  distrobox rm --force "$name"
  podman rmi "$image"
  exit
fi

work=$(realpath "${1:?Usage: setup_container.sh WORK_DIR}")
[[ $EUID -ne 0 ]] || { echo "Do not run this as root" >&2; exit 1; }
[[ ! -e ${CONTAINER_MARK:-/run/.containerenv} ]] || { echo "Run this on Bazzite, not in a container" >&2; exit 1; }
if podman container exists "$name"; then
  echo "$name already exists"
  exit
fi
podman build -t "$image" -f "$here/Containerfile" "$here"
mkdir -p "$work/home"
podman run --rm "$image" cat /etc/infiniti-packages.txt > "$work/container-packages.txt"
# A separate home folder keeps build files out of your own. Your own stays reachable by its full path.
distrobox create --yes --no-entry --name "$name" --image "$image" --home "$work/home" --volume "$work:$work"
echo "Package versions are in $work/container-packages.txt. Enter it with: distrobox enter $name"
