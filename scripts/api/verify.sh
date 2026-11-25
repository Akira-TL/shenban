#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
mkdir -p logs
uv run --no-cache --frozen --no-sync python -m shenban.api.probe "$@" 2>&1 | tee logs/api-verification.log
