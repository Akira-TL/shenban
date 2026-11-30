#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
mkdir -p logs
uv run --no-cache --offline --frozen --no-sync -m shenban.product.avatars.tools.build_catalog \
  2>&1 | tee logs/avatar-catalog-build.log
