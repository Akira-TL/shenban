#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$project_root/frontend"
npm ci --cache "$project_root/outputs/npm-cache" --no-audit --no-fund
