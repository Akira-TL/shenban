#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
browser_skill="${SHENBAN_BROWSER_SKILL:-$HOME/.agents/skills/browser-access/scripts/browser_cdp.py}"
if [[ ! -f "$browser_skill" ]]; then
  printf '%s\n' '未找到 browser-access 的公开控制入口' >&2
  exit 1
fi
export PYTHONDONTWRITEBYTECODE=1
exec uv run --cache-dir "$project_root/outputs/browser-uv-cache" "$browser_skill" \
  --endpoint http://127.0.0.1:9234 "$@"
