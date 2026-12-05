import os
import subprocess
import sys
import warnings
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from numpy.typing import NDArray
from openvoice.api import ToneColorConverter
from safetensors import SafetensorError
from safetensors.torch import load as load_tensors
from safetensors.torch import save as save_tensors

BUNDLE = Path(sys.argv[1])
OPENVOICE = BUNDLE / "models/openvoice"
MELO = BUNDLE / "models/melo"
MODEL_RATE = 22050
OUTPUT_RATE = 16000
EMBEDDING_KEY = "openvoice_v2_f36e7ed_speaker_embedding"
EMBEDDING_SHAPE = (1, 256, 1)
MAX_VOICE_BYTES = 4096
MAX_TEXT_BYTES = 4096
FFMPEG = ("ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y")


def load_converter() -> ToneColorConverter:
    device = os.environ.get("VOICE_ENGINE_DEVICE", "cpu")
    if device not in {"cpu", "cuda"}:
        raise ValueError("VOICE_ENGINE_DEVICE 只能是 cpu 或 cuda。")
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("当前进程无法使用 CUDA。默认设备为 cpu。")

    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r".*weight_norm.*deprecated")
        converter = ToneColorConverter(str(OPENVOICE / "config.json"), device=device, enable_watermark=False)
    if converter.version != "v2" or converter.hps.data.sampling_rate != MODEL_RATE:
        raise ValueError("音色转换器的版本或采样率与预期不符。")

    checkpoint = torch.load(OPENVOICE / "checkpoint.pth", weights_only=True, map_location="cpu", mmap=True)
    converter.model.load_state_dict(checkpoint["model"], strict=True)
    return converter


def checked_embedding(value: torch.Tensor) -> torch.Tensor:
    if tuple(value.shape) != EMBEDDING_SHAPE or value.dtype != torch.float32:
        raise ValueError("声线向量的形状或类型无效。")
    if not torch.isfinite(value).all().item():
        raise ValueError("声线向量包含无效数值。")
    return value


def load_voice(path: Path) -> torch.Tensor:
    if not path.is_file():
        raise ValueError(f"声线文件无法读取：{path}")
    with path.open("rb") as handle:
        payload = handle.read(MAX_VOICE_BYTES + 1)
    if len(payload) > MAX_VOICE_BYTES:
        raise ValueError("声线文件超过大小上限。")

    tensors = load_tensors(payload)
    if tensors.keys() != {EMBEDDING_KEY}:
        raise ValueError("声线文件与当前 OpenVoice V2 权重不兼容。")
    return checked_embedding(tensors[EMBEDDING_KEY])


def normalized_reference(source: Path, target: Path) -> str:
    if not source.is_file():
        raise ValueError(f"参考音频无法读取：{source}")
    subprocess.run(
        (
            *FFMPEG,
            "-protocol_whitelist",
            "file",
            "-f",
            "wav",
            "-i",
            str(source),
            "-t",
            "30",
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            str(MODEL_RATE),
            "-c:a",
            "pcm_f32le",
            str(target),
        ),
        check=True,
    )
    samples, _ = sf.read(target, dtype="float32")
    if samples.size < MODEL_RATE // 10 or not np.isfinite(samples).all():
        raise ValueError(f"参考音频不足 0.1 秒或含无效数值：{source}")
    if np.max(np.abs(samples)) < 0.0001:
        raise ValueError(f"参考音频接近静音：{source}")
    return str(target)


def build(destination: Path, references: list[Path], work: Path) -> None:
    clips = [normalized_reference(path, work / f"ref-{index}.wav") for index, path in enumerate(references)]
    converter = load_converter()
    with torch.inference_mode():
        embedding = checked_embedding(converter.extract_se(clips)).cpu().contiguous()

    artifact = work / "voice.safetensors"
    artifact.write_bytes(save_tensors({EMBEDDING_KEY: embedding}))
    artifact.replace(destination)


def read_text() -> str:
    payload = sys.stdin.buffer.read(MAX_TEXT_BYTES + 1)
    if len(payload) > MAX_TEXT_BYTES:
        raise ValueError("输入文字超过 4096 字节，请分成短句。")
    text = " ".join(payload.decode("utf-8").split())
    if not text or "\x00" in text:
        raise ValueError("请从标准输入传入有效的 UTF-8 文字。")
    return text


def synthesize(text: str) -> tuple[NDArray[np.float32], int]:
    import sherpa_onnx

    vits = sherpa_onnx.OfflineTtsVitsModelConfig(
        model=str(MELO / "model.onnx"),
        lexicon=str(MELO / "lexicon.txt"),
        tokens=str(MELO / "tokens.txt"),
        dict_dir=str(MELO / "dict"),
        noise_scale=0.0,
        noise_scale_w=0.0,
    )
    rules = ("date.fst", "phone.fst", "number.fst", "new_heteronym.fst")
    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(vits=vits, num_threads=2, provider="cpu"),
        rule_fsts=",".join(str(MELO / rule) for rule in rules),
        max_num_sentences=1,
    )
    audio = sherpa_onnx.OfflineTts(config).generate(text, sid=0, speed=1.0)
    samples = np.asarray(audio.samples, dtype="float32")
    if samples.ndim != 1 or samples.size == 0 or not np.isfinite(samples).all():
        raise ValueError("MeloTTS 未能为输入文字生成有效语音。")
    return samples, audio.sample_rate


def write_wave(samples: NDArray[np.float32], rate: int, target: Path, output_rate: int, codec: str) -> None:
    data = samples.astype("<f4", copy=False).tobytes()
    subprocess.run(
        (
            *FFMPEG,
            "-f",
            "f32le",
            "-ar",
            str(rate),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-ar",
            str(output_rate),
            "-c:a",
            codec,
            "-f",
            "wav",
            str(target),
        ),
        input=data,
        check=True,
    )


def render(voice: Path, destination: Path, work: Path) -> None:
    target = load_voice(voice)
    text = read_text()
    base_samples, base_rate = synthesize(text)
    base = work / "base.wav"
    write_wave(base_samples, base_rate, base, MODEL_RATE, "pcm_f32le")

    converter = load_converter()
    source = torch.load(OPENVOICE / "zh.pth", weights_only=True, map_location="cpu")
    source = checked_embedding(source).to(converter.device)
    with torch.inference_mode():
        result = converter.convert(str(base), src_se=source, tgt_se=target.to(converter.device), tau=0.0)
    if result.size == 0 or not np.isfinite(result).all() or np.max(np.abs(result)) < 0.0001:
        raise ValueError("音色转换未生成有效语音。")

    audio = work / "render.wav"
    write_wave(result, MODEL_RATE, audio, OUTPUT_RATE, "pcm_s16le")
    audio.replace(destination)


def main(args: list[str], work: Path) -> None:
    if args[0] == "build":
        destination = Path(args[1]).absolute()
        inputs = [Path(value).absolute() for value in args[2:]]
    else:
        destination = Path(args[2]).absolute()
        inputs = [Path(args[1]).absolute()]

    if not destination.parent.is_dir():
        raise ValueError(f"输出目录不存在：{destination.parent}")
    if destination.resolve() in {path.resolve() for path in inputs}:
        raise ValueError("输出路径与输入路径重合。")
    if args[0] == "build":
        build(destination, inputs, work)
    else:
        render(inputs[0], destination, work)


if __name__ == "__main__":
    try:
        main(sys.argv[3:], Path(sys.argv[2]))
    except (OSError, ValueError, RuntimeError, SafetensorError) as error:
        sys.exit(f"声线引擎：{error}")
    except subprocess.CalledProcessError:
        sys.exit("声线引擎：FFmpeg 音频处理失败。")
