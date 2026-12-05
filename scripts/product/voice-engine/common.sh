set -euo pipefail
umask 077

voice_dir=$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
voice_project=$(cd -P -- "$voice_dir/../../.." && pwd)
voice_output="$voice_project/outputs/product/voice-engine"
voice_bundle="$voice_output/runtime-v1"
voice_python="$voice_project/.venv/bin/python"

export UV_CACHE_DIR="$voice_output/cache/uv"
export UV_PYTHON_DOWNLOADS=never
export XDG_CACHE_HOME="$voice_output/cache"
export TORCH_HOME="$voice_output/cache/torch"
export CUDA_CACHE_PATH="$voice_output/cache/cuda"
export TMPDIR="$voice_output/tmp"

voice_check_runtime() {
  if [[ ! -x "$voice_python" ]] || ! command -v uv >/dev/null; then
    printf '%s\n' '声线引擎需要项目 .venv 和 uv。' >&2
    exit 1
  fi
}
