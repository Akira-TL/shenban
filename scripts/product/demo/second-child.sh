#!/usr/bin/env bash
set -euo pipefail
umask 077

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
cd -- "$root"
exec env -i PATH="$PATH" PYTHONPATH="$root/scripts/product/family-demo:$root" \
  PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 \
  uv run --no-cache --offline --frozen --no-sync "$root/scripts/product/demo/second-child.py" "$@"
