#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
mkdir -p logs
export HF_HOME="$project_root/models/hf-cache"
export CUDA_CACHE_PATH="$project_root/models/cuda-cache"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
uv run --no-cache --frozen --no-sync python -m shenban.asr.evaluation.precision "$@" 2>&1 |
  tee -a logs/precision-diagnosis.log
