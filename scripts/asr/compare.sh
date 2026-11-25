#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
mkdir -p logs
export MPLCONFIGDIR="$project_root/outputs/matplotlib-cache"
uv run --no-cache --frozen --no-sync python -m shenban.asr.evaluation.cli "$@" 2>&1 | tee logs/comparison.log
