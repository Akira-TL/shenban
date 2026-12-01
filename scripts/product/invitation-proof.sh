#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
exec uv run --no-cache --offline --frozen --no-sync python -m shenban.product.organizations.invitations "$@"
