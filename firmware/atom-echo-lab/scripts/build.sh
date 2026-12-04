#!/usr/bin/env bash
set -euo pipefail

firmware_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
repo_dir=$(cd -- "$firmware_dir/../.." && pwd -P)
build_dir="$repo_dir/outputs/product/atom-echo-lab-build"
release_dir="$repo_dir/outputs/product/atom-echo-lab-release"

if [[ ! -x ${IDF_PATH:-}/tools/idf.py ]] || ! command -v xtensa-esp32-elf-gcc >/dev/null; then
    printf '%s\n' '请先启用带 ESP32 工具的 ESP-IDF 5.4.1 环境。' >&2
    exit 2
fi
for output_dir in "$build_dir" "$release_dir"; do
    if [[ $(realpath -m -- "$output_dir") != "$output_dir" ]]; then
        printf '%s\n' '构建输出目录必须位于仓库指定位置。' >&2
        exit 2
    fi
done
mkdir -p -- "$build_dir/tmp" "$release_dir"
export TMPDIR="$build_dir/tmp"
export PYTHONDONTWRITEBYTECODE=1
export IDF_TARGET=esp32
export IDF_COMPONENT_MANAGER=0
export CCACHE_DISABLE=1

idf=("$IDF_PATH/tools/idf.py" -C "$firmware_dir" -B "$build_dir"
     -D "SDKCONFIG=$build_dir/sdkconfig" -D CMAKE_DISABLE_FIND_PACKAGE_Git=TRUE)
"${idf[@]}" build
"${idf[@]}" merge-bin -o "$release_dir/atom-echo-lab-esp32-merged.bin"
