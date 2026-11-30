#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
exec uv run --no-cache --frozen --no-sync -m shenban.product.consents.issuance "$@"
