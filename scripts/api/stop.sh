#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root"
instance="${SHENBAN_API_INSTANCE:-inference-api}"
if [[ ! "$instance" =~ ^[a-z][a-z0-9-]{0,47}$ ]]; then
  printf '%s\n' '本地实例名无效' >&2
  exit 1
fi
pid_file="$project_root/logs/$instance.pid"
if [[ ! -f "$pid_file" ]]; then
  printf '%s\n' '本项目没有运行中的接口记录'
  exit 0
fi
server_pid="$(< "$pid_file")"
if [[ ! "$server_pid" =~ ^[0-9]+$ ]]; then
  printf '运行记录无效，请检查 logs/%s.pid\n' "$instance" >&2
  exit 1
fi
if ! kill -0 "$server_pid" 2>/dev/null; then
  rm -f -- "$pid_file"
  printf '%s\n' '已清理失效的接口运行记录'
  exit 0
fi
process_root="$(readlink -f "/proc/$server_pid/cwd")"
process_args="$(tr '\0' ' ' < "/proc/$server_pid/cmdline")"
if [[ "$process_root" != "$project_root" || "$process_args" != *scripts/api/start.sh* ]]; then
  printf '%s\n' '运行记录不属于本项目接口，拒绝停止该进程' >&2
  exit 1
fi
kill -TERM "$server_pid"
printf '%s\n' '已请求停止本地接口，正在释放模型和删除临时文件'
