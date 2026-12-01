#!/usr/bin/env bash
set -euo pipefail
umask 077
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
cd "$root"
scratch="$root/outputs/family-demo/.tmp"
if [[ "$(realpath -m -- "$scratch")" != "$scratch" ]]; then
    echo "演示临时目录须位于项目输出目录内。" >&2
    exit 2
fi
mkdir -p -- "$scratch"
export TMPDIR="$scratch"
export PYTHONDONTWRITEBYTECODE=1
unset SSLKEYLOGFILE
exec uv run --no-cache --offline --frozen --no-sync -m tests.product.family_demo.cli "$@"
