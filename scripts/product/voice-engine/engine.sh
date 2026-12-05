#!/usr/bin/env bash
set -euo pipefail

usage() {
  printf '%s\n' \
    '用法：engine.sh build <输出声线文件> <输入 WAV 1> [WAV 2 ...]' \
    '      engine.sh render <声线文件> <输出 WAV> < UTF-8 文本' >&2
  exit 2
}

private_work_dir() {
  local path=$1 resolved owner mode
  resolved=$(realpath -e -- "$path") || return 1
  [[ "$path" == "$resolved" && "$resolved" == "$voice_project/"* ]] || return 1
  [[ -d "$resolved" && -w "$resolved" && -x "$resolved" ]] || return 1
  read -r owner mode < <(stat -c '%u %a' -- "$resolved") || return 1
  [[ "$owner" == "$EUID" && "$mode" =~ ^[0-7]{3,4}$ ]] || return 1
  (( (8#$mode & 077) == 0 ))
}

case "${1:-}" in
  build) (( $# >= 3 )) || usage ;;
  render) (( $# == 3 )) || usage ;;
  *) usage ;;
esac

source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"
voice_check_runtime
if [[ ! -f "$voice_bundle/ready" ]]; then
  printf '先运行 %s/prepare.sh。\n' "$voice_dir" >&2
  exit 1
fi

if [[ -n "${SHENBAN_VOICE_ENGINE_TMPDIR:-}" ]]; then
  if ! private_work_dir "$SHENBAN_VOICE_ENGINE_TMPDIR"; then
    printf '%s\n' 'SHENBAN_VOICE_ENGINE_TMPDIR 须为本项目内当前用户所有的私有真实目录。' >&2
    exit 2
  fi
  TMPDIR="$SHENBAN_VOICE_ENGINE_TMPDIR"
else
  mkdir -p -- "$TMPDIR"
fi
work=$(mktemp -d "$TMPDIR/engine.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
export TMPDIR="$work"
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4
export PYTHONPATH="$voice_bundle/site:$voice_bundle/vendor"
unset PYTHONHOME

run=(uv --no-config run --offline --no-project --no-env-file --python "$voice_python"
  "$voice_python" -P -s -B "$voice_dir/engine.py" "$voice_bundle" "$work")

if [[ "$1" == render ]]; then
  result=0
  timeout --kill-after=1s 59s "${run[@]}" "$@" || result=$?
  if (( result == 124 )); then
    printf '%s\n' '声线渲染超出 60 秒。' >&2
  elif (( result == 137 )); then
    printf '%s\n' '声线渲染进程被强制终止。' >&2
  fi
  exit "$result"
fi

"${run[@]}" "$@"
