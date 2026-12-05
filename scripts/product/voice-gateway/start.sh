#!/usr/bin/env bash
set -euo pipefail
if [[ "$#" != 1 ]]; then
    printf '用法：%s <私有目录>\n' "$0" >&2
    exit 2
fi
gateway_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
instance_dir="$(cd -- "$1" && pwd -P)"
cd -- "$gateway_dir/../../.."
umask 077
unset SSLKEYLOGFILE
export PYTHONDONTWRITEBYTECODE=1
exec uv run --no-cache --offline --frozen --no-sync "$gateway_dir/server.py" serve "$instance_dir"
