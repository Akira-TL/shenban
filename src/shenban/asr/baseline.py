import argparse
import importlib.metadata
import time
from collections import defaultdict
from pathlib import Path
from typing import Literal

import torch

from shenban.asr.config import ModelConfig, load_model_config
from shenban.asr.data import DataSelection, load_selection, load_split
from shenban.asr.metrics import CharacterScore, aggregate_scores, character_errors, normalize_text
from shenban.asr.runtime import WhisperRuntime
from shenban.asr.training.artifacts import TrainedAdapter, load_trained_adapter
from shenban.records import Record

EvaluationSplit = Literal["dev", "test"]


class EvaluationRun(Record):
    model: ModelConfig
    adapter: TrainedAdapter | None = None
    data: DataSelection
    split: EvaluationSplit
    batch_size: int
    normalization_version: Literal["cer-zh-v2"] = "cer-zh-v2"
    torch_version: str
    transformers_version: str
    converter_version: str
    gpu_name: str


class Prediction(Record):
    sample_id: str
    speaker_id: str
    reference: str
    prediction: str
    score: CharacterScore
    seen_in_mdsc_training: bool
    amortized_latency_ms: float
    peak_gpu_bytes: int | None


class SpeakerScore(Record):
    speaker_id: str
    samples: int
    score: CharacterScore


class BaselineSummary(Record):
    run: EvaluationRun
    training_global_step: int = 0
    samples: int
    score: CharacterScore
    exact_matches: int
    by_speaker: tuple[SpeakerScore, ...]
    seen_training_text_samples: int
    unseen_training_text_samples: int
    seen_training_text_score: CharacterScore | None
    unseen_training_text_score: CharacterScore | None
    inference_seconds: float
    audio_seconds: float
    real_time_factor: float
    peak_gpu_bytes: int
    optimizer_steps: Literal[0] = 0


def summarize(run: EvaluationRun, predictions: list[Prediction], audio_seconds: float) -> BaselineSummary:
    grouped: defaultdict[str, list[Prediction]] = defaultdict(list)
    for prediction in predictions:
        grouped[prediction.speaker_id].append(prediction)
    seen = [prediction for prediction in predictions if prediction.seen_in_mdsc_training]
    unseen = [prediction for prediction in predictions if not prediction.seen_in_mdsc_training]
    seconds = sum(prediction.amortized_latency_ms for prediction in predictions) / 1000
    return BaselineSummary(
        run=run,
        training_global_step=run.adapter.training.global_step if run.adapter is not None else 0,
        samples=len(predictions),
        score=aggregate_scores(prediction.score for prediction in predictions),
        exact_matches=sum(prediction.score.errors == 0 for prediction in predictions),
        by_speaker=tuple(
            SpeakerScore(
                speaker_id=speaker,
                samples=len(entries),
                score=aggregate_scores(entry.score for entry in entries),
            )
            for speaker, entries in sorted(grouped.items())
        ),
        seen_training_text_samples=len(seen),
        unseen_training_text_samples=len(unseen),
        seen_training_text_score=aggregate_scores(prediction.score for prediction in seen) if seen else None,
        unseen_training_text_score=aggregate_scores(prediction.score for prediction in unseen) if unseen else None,
        inference_seconds=seconds,
        audio_seconds=audio_seconds,
        real_time_factor=seconds / audio_seconds,
        peak_gpu_bytes=max(prediction.peak_gpu_bytes or 0 for prediction in predictions),
    )


def evaluate(run: EvaluationRun, output: Path, resume: bool = False) -> BaselineSummary:
    records = load_split(run.data, run.split)
    known = {normalize_text(sample.reference_text) for sample in load_split(run.data, "train")}
    metadata = output / "run.json"
    prediction_file = output / "predictions.jsonl"
    if metadata.exists():
        if not resume or EvaluationRun.model_validate_json(metadata.read_text()) != run:
            raise ValueError("已有运行需要显式恢复，且模型、数据、环境和协议必须相同")
    else:
        output.mkdir(parents=True, exist_ok=False)
        metadata.write_text(run.model_dump_json(indent=2) + "\n")
    completed = (
        [Prediction.model_validate_json(line) for line in prediction_file.read_text().splitlines()]
        if prediction_file.exists()
        else []
    )
    completed_ids = {prediction.sample_id for prediction in completed}
    expected_ids = {sample.sample_id for sample in records}
    if len(completed_ids) != len(completed) or not completed_ids.issubset(expected_ids):
        raise ValueError("已有预测含重复或其他划分的样本")
    remaining = [sample for sample in records if sample.sample_id not in completed_ids]
    if remaining:
        runtime = WhisperRuntime(run.model, adapter=run.adapter)
        started = time.perf_counter()
        with prediction_file.open("a") as stream:
            for offset in range(0, len(remaining), run.batch_size):
                batch = remaining[offset : offset + run.batch_size]
                result = runtime.transcribe([run.data.manifest.parent / sample.audio_path for sample in batch])
                for sample, text in zip(batch, result.texts, strict=True):
                    prediction = Prediction(
                        sample_id=sample.sample_id,
                        speaker_id=sample.speaker_id,
                        reference=sample.reference_text,
                        prediction=text,
                        score=character_errors(sample.reference_text, text),
                        seen_in_mdsc_training=normalize_text(sample.reference_text) in known,
                        amortized_latency_ms=result.elapsed_ms / len(batch),
                        peak_gpu_bytes=result.peak_gpu_bytes,
                    )
                    completed.append(prediction)
                    stream.write(prediction.model_dump_json() + "\n")
                stream.flush()
                if offset == 0 or len(completed) % 100 == 0 or len(completed) == len(records):
                    print(
                        f"{run.split}：{len(completed)}/{len(records)}，"
                        f"本次已用 {time.perf_counter() - started:.1f} 秒",
                        flush=True,
                    )
    if len(completed) != len(records):
        raise ValueError("预测数量不完整，拒绝生成完整基线结论")
    summary = summarize(run, completed, sum(sample.duration_seconds for sample in records))
    (output / "summary.json").write_text(summary.model_dump_json(indent=2) + "\n")
    return summary


class Arguments(argparse.Namespace):
    split: EvaluationSplit
    batch_size: int
    output: Path
    resume: bool
    adapter: Path | None


def main() -> None:
    parser = argparse.ArgumentParser(description="运行固定协议的完整零适配基线，不更新参数")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(namespace=Arguments())
    if not 1 <= args.batch_size <= 16 or not torch.cuda.is_available():
        raise ValueError("需要有效批次大小和可访问的 CUDA 显卡")
    model = load_model_config()
    adapter = load_trained_adapter(args.adapter, model) if args.adapter is not None else None
    output = args.output or Path("outputs/whisper-small-adapted-v1" if adapter else "outputs/whisper-small-baseline-v1")
    run = EvaluationRun(
        model=model,
        adapter=adapter,
        data=load_selection(),
        split=args.split,
        batch_size=args.batch_size,
        torch_version=str(torch.__version__),
        transformers_version=importlib.metadata.version("transformers"),
        converter_version=importlib.metadata.version("opencc-python-reimplemented"),
        gpu_name=torch.cuda.get_device_name(),
    )
    summary = evaluate(run, output / args.split, args.resume)
    print(summary.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
