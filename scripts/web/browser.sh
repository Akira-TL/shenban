#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
output_root="$(realpath "$project_root/outputs")"
if [[ "$output_root" != "$project_root/outputs" ]]; then
  printf '%s\n' '浏览器验证目录必须位于本项目 outputs 内' >&2
  exit 1
fi
browser_binary="${SHENBAN_BROWSER_BINARY:-}"
if [[ -z "$browser_binary" ]]; then
  for candidate in "$HOME"/.cache/ms-playwright/chromium-*/chrome-linux64/chrome; do
    if [[ -x "$candidate" ]]; then
      browser_binary="$candidate"
    fi
  done
fi
if [[ ! -x "$browser_binary" ]]; then
  printf '%s\n' '请通过 SHENBAN_BROWSER_BINARY 指定现有 Chromium 可执行文件' >&2
  exit 1
fi
browser_root="$output_root/communication-browser"
mkdir -p "$browser_root/cache" "$browser_root/config" "$browser_root/data" logs
export XDG_CACHE_HOME="$browser_root/cache"
export XDG_CONFIG_HOME="$browser_root/config"
export XDG_DATA_HOME="$browser_root/data"
export DISPLAY="${DISPLAY:-:0}"
browser_url="${SHENBAN_BROWSER_URL:-about:blank}"
case "$browser_url" in
  about:blank|http://127.0.0.1:*|http://localhost:*) ;;
  *) printf '%s\n' '此验证入口仅打开本机页面' >&2; exit 1 ;;
esac
exec "$browser_binary" --ozone-platform=x11 --no-first-run --no-default-browser-check \
  --disable-background-networking --disable-component-update --disable-sync \
  --disable-gpu --disable-features=Vulkan,WebGPU \
  --enable-automation --remote-debugging-address=127.0.0.1 --remote-debugging-port=9234 \
  --user-data-dir="$browser_root/profile" --window-size=1487,1058 \
  "$browser_url" >> logs/communication-browser.log 2>&1
