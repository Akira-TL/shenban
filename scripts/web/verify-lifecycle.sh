#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
target="${1:?请传入项目专用浏览器的页面ID}"
control=(bash scripts/web/browser-control.sh --json)
page=(--target "$target" --expected-url http://127.0.0.1:8765/)
restore="$(cat <<'JS'
(() => {
  if (globalThis.__shenbanLifecycleFetch) {
    globalThis.fetch = globalThis.__shenbanLifecycleFetch;
    delete globalThis.__shenbanLifecycleFetch;
  }
  return true;
})()
JS
)"
lifecycle_cleanup() {
  "${control[@]}" eval --target "$target" --expected-origin http://127.0.0.1:8765 \
    "$restore" >/dev/null 2>&1 || true
}
trap lifecycle_cleanup EXIT
prepare="$(cat <<'JS'
(() => {
  if (document.querySelector('#record-button').disabled) throw new Error('请先取消现有等待');
  if (document.querySelector('#draft-text').value) throw new Error('测试页必须为空会话');
  globalThis.__shenbanLifecycleFetch = globalThis.fetch;
  globalThis.fetch = () => new Promise(() => {});
  return {prepared: true};
})()
JS
)"
verify="$(cat <<'JS'
(() => {
  try {
    const before = document.querySelector('#record-button').disabled;
    if (!before) throw new Error('未进入预期等待状态');
    dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}));
    dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
    const ready = !document.querySelector('#record-button').disabled;
    const waiting = !document.querySelector('#processing').hidden;
    if (!ready || waiting) throw new Error('页面恢复后仍残留等待状态');
    return {beforeBusy: before, restoredReady: ready, waiting};
  } finally {
    globalThis.fetch = globalThis.__shenbanLifecycleFetch;
    delete globalThis.__shenbanLifecycleFetch;
  }
})()
JS
)"
"${control[@]}" eval "${page[@]}" "$prepare"
"${control[@]}" click '#example-button' "${page[@]}" --no-observe
"${control[@]}" eval "${page[@]}" "$verify"
