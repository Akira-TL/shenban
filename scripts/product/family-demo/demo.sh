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
case "${1:-}" in
    prepare-access|access-credential|purpose-evidence|approve-capture|prepare-assessment-recording|start-access)
        exec env -i PATH="$PATH" PYTHONPATH="$root" TMPDIR="$scratch" PYTHONDONTWRITEBYTECODE=1 \
            uv run --no-cache --offline --frozen --no-sync scripts/product/family-demo/access.py "$@"
        ;;
esac
exec uv run --no-cache --offline --frozen --no-sync -m tests.product.family_demo.cli "$@"
