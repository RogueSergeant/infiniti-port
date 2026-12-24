#!/usr/bin/env bash
# Usage: apply.sh SOURCE_TREE KERNEL_DIR   (see apply.py)
set -euo pipefail
exec python3 -I "$(cd "$(dirname "$0")" && pwd)/apply.py" "$@"
