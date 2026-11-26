#!/usr/bin/env bash
set -euo pipefail
project_root="$(git rev-parse --show-toplevel)"
cd "$project_root"
while IFS= read -r -d '' staged_path; do
  case "$staged_path" in
    *.py)
      git show ":$staged_path" |
        uv run --no-cache --offline --frozen --no-sync ruff format --check --stdin-filename "$staged_path" -
      ;;
    *.sh|.githooks/pre-commit)
      bash -n <(git show ":$staged_path")
      ;;
    frontend/package-lock.json)
      ;;
    frontend/*.ts|frontend/*.css|frontend/*.html|frontend/*.json)
      if [[ ! -x frontend/node_modules/.bin/prettier ]]; then
        printf '%s\n' '请先运行 bash scripts/web/setup.sh 安装项目前端格式化工具' >&2
        exit 1
      fi
      git show ":$staged_path" |
        frontend/node_modules/.bin/prettier --check --stdin-filepath "$staged_path"
      ;;
  esac
done < <(git diff --cached --name-only --diff-filter=ACMR -z)
