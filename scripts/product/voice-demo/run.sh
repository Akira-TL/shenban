#!/usr/bin/env bash
set -euo pipefail
umask 077
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
cd -- "$root"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$root:$root/scripts/product/family-demo"
case "${1:-}" in
  prepare)
    shift
    exec uv run --offline --no-cache --frozen --no-sync scripts/product/voice-demo/prepare.py "$@"
    ;;
  exercise)
    shift
    exec uv run --offline --no-cache --frozen --no-sync scripts/product/voice-demo/exercise.py "$@"
    ;;
  *)
    printf '%s\n' '用法：run.sh {prepare|exercise} --run 实例名。运行子命令的 --help 可查看参数。' >&2
    exit 2
    ;;
esac
