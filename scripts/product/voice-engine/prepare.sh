#!/usr/bin/env bash
set -euo pipefail

source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"
voice_check_runtime

openvoice_code=74a1d147b17a8c3092dd5430504bd83ef6c7eb23
openvoice_weights=f36e7edfe1684461a8343844af60babc2efbb727
melo_weights=a0d5c6a264c0ef92d70d8661d8cc502d79627cd6
openvoice_url="https://raw.githubusercontent.com/myshell-ai/OpenVoice/$openvoice_code"
openvoice_hub="https://huggingface.co/myshell-ai/OpenVoiceV2/resolve/$openvoice_weights"
melo_hub="https://huggingface.co/csukuangfj/vits-melo-tts-zh_en/resolve/$melo_weights"
stage="$voice_output/.prepare-v1"

mkdir -p -- "$TMPDIR"
exec 9>"$voice_output/prepare.lock"
flock -x 9
if [[ -f "$voice_bundle/ready" ]]; then
  exit 0
fi

fetch() {
  local url=$1 dest=$2
  if [[ -s "$dest" ]]; then
    return
  fi

  mkdir -p -- "$(dirname -- "$dest")"
  curl -q --fail --silent --show-error --location --max-redirs 8 \
    --proto '=https' --proto-redir '=https' --connect-timeout 12 \
    --max-time 240 --retry 2 --retry-all-errors --output "$dest.part" "$url"
  test -s "$dest.part"
  mv -fT -- "$dest.part" "$dest"
}

fetch_openvoice_code() {
  local file
  for file in api attentions commons mel_processing models modules transforms utils; do
    fetch "$openvoice_url/openvoice/$file.py" "$stage/upstream/openvoice/$file.py"
  done
  fetch "$openvoice_url/LICENSE" "$stage/upstream/LICENSE"
}

fetch_openvoice_weights() {
  local dest="$stage/models/openvoice"
  fetch "$openvoice_hub/converter/config.json" "$dest/config.json"
  fetch "$openvoice_hub/converter/checkpoint.pth" "$dest/checkpoint.pth"
  fetch "$openvoice_hub/base_speakers/ses/zh.pth" "$dest/zh.pth"
}

fetch_melo_weights() {
  local file dest="$stage/models/melo"
  fetch "$melo_hub/model.onnx" "$dest/model.onnx"
  for file in LICENSE tokens.txt lexicon.txt date.fst number.fst phone.fst new_heteronym.fst; do
    fetch "$melo_hub/$file" "$dest/$file"
  done
  for file in jieba.dict.utf8 hmm_model.utf8 user.dict.utf8 idf.utf8 stop_words.utf8; do
    fetch "$melo_hub/dict/$file" "$dest/dict/$file"
  done
}

install_runtime() {
  env -u UV_INDEX -u UV_EXTRA_INDEX_URL -u UV_INDEX_URL -u UV_FIND_LINKS \
    -u UV_ALLOW_INSECURE_HOST uv --no-config pip install \
    --python "$voice_python" --no-deps --only-binary :all: --link-mode copy \
    --default-index https://pypi.org/simple --target "$stage/site" \
    -r "$voice_dir/requirements.txt"
}

pids=()
fetch_openvoice_code & pids+=("$!")
fetch_openvoice_weights & pids+=("$!")
fetch_melo_weights & pids+=("$!")
install_runtime & pids+=("$!")

result=0
for pid in "${pids[@]}"; do
  wait "$pid" || result=1
done
if (( result != 0 )); then
  printf '%s\n' '声线运行环境准备失败，可重试 prepare.sh。' >&2
  exit "$result"
fi

rm -rf -- "$stage/vendor"
mkdir -p -- "$stage/vendor"
cp -R -- "$stage/upstream/." "$stage/vendor/"
touch -- "$stage/vendor/openvoice/__init__.py"
patch --batch --forward --fuzz=0 --no-backup-if-mismatch -d "$stage/vendor" -p1 \
  < "$voice_dir/openvoice-cpu.patch"
touch -- "$stage/ready"
mv -T -- "$stage" "$voice_bundle"
