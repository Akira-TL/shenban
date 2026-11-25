import argparse
import time
from pathlib import Path
from typing import Literal, Protocol, cast

import torch
from peft import PeftModel
from torch import Tensor
from transformers import WhisperFeatureExtractor, WhisperForConditionalGeneration, WhisperProcessor
from transformers.tokenization_utils_base import BatchEncoding

from shenban.asr.config import ModelConfig, load_model_config
from shenban.asr.training.artifacts import TrainedAdapter, load_trained_adapter
from shenban.preparation import prepare_audio
from shenban.records import PreparedSample, Record


class InferenceBatch(Record):
    texts: tuple[str, ...]
    elapsed_ms: float
    peak_gpu_bytes: int | None


class SmokeSample(Record):
    sample_id: str
    speaker_id: str
    reference: str
    prediction: str


class SmokeReport(Record):
    model: ModelConfig
    adapter: TrainedAdapter | None = None
    training_global_step: int = 0
    device: str
    torch_version: str
    cuda_version: str | None
    gpu_name: str | None
    compute_capability: str | None
    total_gpu_bytes: int | None
    free_gpu_bytes: int | None
    model_load_seconds: float
    inference: InferenceBatch
    samples: tuple[SmokeSample, ...]
    optimizer_steps: Literal[0] = 0


class TokenizerAssets(Protocol):
    pad_token_id: int | None

    def __call__(self, text: str | list[str], *, return_tensors: Literal["pt"] | None = None) -> BatchEncoding: ...


class ProcessorAssets(Protocol):
    feature_extractor: WhisperFeatureExtractor
    tokenizer: TokenizerAssets

    def batch_decode(self, sequences: Tensor, *, skip_special_tokens: bool) -> list[str]: ...


class WhisperRuntime:
    def __init__(
        self, config: ModelConfig, device: Literal["cuda", "cpu"] = "cuda", adapter: TrainedAdapter | None = None
    ) -> None:
        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("当前执行环境不能使用 CUDA；请在具备显卡访问的环境运行")
        started = time.perf_counter()
        self.config = config
        self.adapter = adapter
        self.adapter_wrapper: PeftModel | None = None
        self.device = torch.device(device)
        torch.manual_seed(config.seed)
        self.processor = cast(
            ProcessorAssets,
            WhisperProcessor.from_pretrained(
                str(config.local_directory), local_files_only=True, language=config.language, task=config.task
            ),
        )
        self.model = WhisperForConditionalGeneration.from_pretrained(
            str(config.local_directory),
            local_files_only=True,
            dtype=torch.float32,
            attn_implementation="sdpa",
        ).to(self.device)
        if adapter is not None:
            self.adapter_wrapper = PeftModel.from_pretrained(self.model, str(adapter.directory), is_trainable=False).to(
                self.device
            )
            self.adapter_wrapper.eval()
            self.model = cast(WhisperForConditionalGeneration, self.adapter_wrapper.get_base_model())
            if not any("lora_" in name for name, _ in self.model.named_parameters()):
                raise ValueError("模型中没有加载预期的 LoRA 适配层")
        self.model.eval()
        self.model.generation_config.forced_decoder_ids = None
        self.model.generation_config.language = config.language
        self.model.generation_config.task = config.task
        self.model.generation_config.max_new_tokens = config.max_new_tokens
        self.model.generation_config.num_beams = config.num_beams
        self.model.generation_config.do_sample = False
        self.load_seconds = time.perf_counter() - started

    def transcribe(self, paths: list[Path]) -> InferenceBatch:
        if not paths:
            raise ValueError("音频批次不能为空")
        if self.device.type == "cuda":
            torch.cuda.synchronize()
            torch.cuda.reset_peak_memory_stats()
        started = time.perf_counter()
        signals = []
        for path in paths:
            audio = prepare_audio(path.read_bytes())
            if audio.sample_rate != 16000:
                raise ValueError("模型只接收已准备的 16 kHz 音频")
            signals.append(audio.signal)
        batch = self.processor.feature_extractor(
            signals, sampling_rate=16000, return_tensors="pt", return_attention_mask=True
        )
        features = cast(Tensor, batch.input_features).to(device=self.device, dtype=self.model.dtype)
        mask = cast(Tensor, batch.attention_mask).to(self.device)
        with (
            torch.inference_mode(),
            torch.autocast(device_type=self.device.type, dtype=torch.float16, enabled=self.device.type == "cuda"),
        ):
            generated = self.model.generate(
                input_features=features,
                attention_mask=mask,
                language=self.config.language,
                task=self.config.task,
                max_new_tokens=self.config.max_new_tokens,
                num_beams=self.config.num_beams,
                do_sample=False,
                return_timestamps=False,
            )
        texts = tuple(self.processor.batch_decode(generated, skip_special_tokens=True))
        if self.device.type == "cuda":
            torch.cuda.synchronize()
        return InferenceBatch(
            texts=texts,
            elapsed_ms=(time.perf_counter() - started) * 1000,
            peak_gpu_bytes=torch.cuda.max_memory_allocated() if self.device.type == "cuda" else None,
        )


class Arguments(argparse.Namespace):
    config: Path
    manifest: Path
    output: Path
    adapter: Path | None


def main() -> None:
    parser = argparse.ArgumentParser(description="运行真实训练录音的零适配推理，不更新模型参数")
    parser.add_argument("--config", type=Path, default=Path("configs/whisper-small.json"))
    parser.add_argument("--manifest", type=Path, default=Path("data/processed/mdsc-prepared-v1/manifest.jsonl"))
    parser.add_argument("--output", type=Path, default=Path("outputs/model-smoke.json"))
    parser.add_argument("--adapter", type=Path)
    args = parser.parse_args(namespace=Arguments())
    config = load_model_config(args.config)
    records = [PreparedSample.model_validate_json(line) for line in args.manifest.read_text().splitlines()]
    selected_ids = ("DF0001_0001", "DM0017_0095", "DF0007_0010")
    selected = [next(sample for sample in records if sample.sample_id == name) for name in selected_ids]
    if any(sample.split != "train" or sample.subset != "main" for sample in selected):
        raise ValueError("最小运行验证只使用训练组录音")
    adapter = load_trained_adapter(args.adapter, config) if args.adapter is not None else None
    runtime = WhisperRuntime(config, adapter=adapter)
    inference = runtime.transcribe([args.manifest.parent / sample.audio_path for sample in selected])
    free, total = torch.cuda.mem_get_info()
    capability = torch.cuda.get_device_capability()
    report = SmokeReport(
        model=config,
        adapter=adapter,
        training_global_step=adapter.training.global_step if adapter is not None else 0,
        device="cuda",
        torch_version=str(torch.__version__),
        cuda_version=torch.version.cuda,
        gpu_name=torch.cuda.get_device_name(),
        compute_capability=f"{capability[0]}.{capability[1]}",
        total_gpu_bytes=total,
        free_gpu_bytes=free,
        model_load_seconds=runtime.load_seconds,
        inference=inference,
        samples=tuple(
            SmokeSample(
                sample_id=sample.sample_id,
                speaker_id=sample.speaker_id,
                reference=sample.reference_text,
                prediction=text,
            )
            for sample, text in zip(selected, inference.texts, strict=True)
        ),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report.model_dump_json(indent=2) + "\n")
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
