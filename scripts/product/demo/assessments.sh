#!/usr/bin/env bash
set -euo pipefail
umask 077
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
cd "$project_root"
export PYTHONDONTWRITEBYTECODE=1
exec uv run --no-cache --offline --frozen --no-sync python scripts/product/demo/assessments.py "$@"
