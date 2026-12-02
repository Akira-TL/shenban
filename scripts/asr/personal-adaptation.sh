#!/usr/bin/env bash
set -euo pipefail
exec >/dev/null 2>&1
directory="${1:?}"
shift
if [[ "$directory" != /* ]]; then
  directory="$(pwd -P)/$directory"
fi
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
export HF_HUB_OFFLINE=1
export HF_HUB_DISABLE_TELEMETRY=1
export TRANSFORMERS_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
export PYTHONDONTWRITEBYTECODE=1
exec uv run --no-cache --offline --frozen --no-sync python -m shenban.asr.personal "$directory" "$@"
