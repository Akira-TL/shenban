#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
mkdir -p logs outputs/api-tmp
instance="${SHENBAN_API_INSTANCE:-inference-api}"
if [[ ! "$instance" =~ ^[a-z][a-z0-9-]{0,47}$ ]]; then
  printf '%s\n' '本地实例名无效' >&2
  exit 1
fi
pid_file="$project_root/logs/$instance.pid"
log_file="$project_root/logs/$instance.log"
if ! (set -o noclobber; printf '%s\n' "$$" > "$pid_file"); then
  printf '%s\n' '服务已有运行记录，请先执行 bash scripts/api/stop.sh' >&2
  exit 1
fi
server_pid=""
cleanup() {
  trap - EXIT INT TERM
  if [[ -n "$server_pid" ]]; then
    kill -TERM "$server_pid" 2>/dev/null || true
    wait "$server_pid" 2>/dev/null || true
  fi
  rm -f -- "$pid_file"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
export HF_HOME="$project_root/models/hf-cache"
export CUDA_CACHE_PATH="$project_root/models/cuda-cache"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export MPLCONFIGDIR="${MPLCONFIGDIR:-$project_root/outputs/matplotlib-cache}"
export SHENBAN_INSECURE_LOCAL_COOKIE="${SHENBAN_INSECURE_LOCAL_COOKIE:-1}"
export SHENBAN_ALLOW_SYNTHETIC_DATA="${SHENBAN_ALLOW_SYNTHETIC_DATA:-1}"
product_database="${SHENBAN_PRODUCT_DATABASE:-outputs/product/state.sqlite3}"
export SHENBAN_ERASURE_LEDGER="${SHENBAN_ERASURE_LEDGER:-${product_database}.erasure.sqlite3}"
port="${SHENBAN_API_PORT:-8765}"
printf '本地演示：http://127.0.0.1:%s；日志：logs/%s.log\n' "$port" "$instance"
uv run --no-cache --frozen --no-sync python -m uvicorn shenban.api.app:create_app \
  --factory --host 127.0.0.1 --port "$port" --workers 1 --no-access-log \
  --limit-concurrency 64 --timeout-graceful-shutdown 30 >> "$log_file" 2>&1 &
server_pid=$!
wait "$server_pid"
