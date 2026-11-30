#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
mkdir -p logs
uv run --no-cache --offline --frozen --no-sync -m shenban.product.avatars.cli "$@" 2>&1 | tee -a logs/avatar-cleanup.log
