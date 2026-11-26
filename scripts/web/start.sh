#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
bash "$project_root/scripts/web/build.sh"
exec bash "$project_root/scripts/api/start.sh"
