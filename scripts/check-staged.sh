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
  esac
done < <(git diff --cached --name-only --diff-filter=ACMR -z)
