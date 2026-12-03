#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# -ne 1 || "${1:-}" != --synthetic-only ]]; then
  printf '%s\n' '用法：bash scripts/product/demo/ops.sh --synthetic-only' >&2
  exit 2
fi

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
cd -- "$root"
export PYTHONDONTWRITEBYTECODE=1
exec uv run --no-cache --offline --frozen --no-sync python scripts/product/demo/ops.py --synthetic-only
