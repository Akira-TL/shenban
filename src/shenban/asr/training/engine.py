import importlib.metadata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import torch
from peft import LoraConfig, PeftModel, get_peft_model
from transformers import Seq2SeqTrainer, Seq2SeqTrainingArguments, WhisperProcessor
from transformers.data.data_collator import DataCollator
from transformers.trainer_utils import EvalPrediction

from shenban.asr.baseline import BaselineSummary
from shenban.asr.config import ModelConfig, load_model_config
from shenban.asr.data import DataSelection, load_selection, load_split
from shenban.asr.metrics import aggregate_scores, character_errors
from shenban.asr.runtime import ProcessorAssets, WhisperRuntime
from shenban.asr.training.config import TrainingSettings
from shenban.asr.training.data import AudioDataset, TrainingCollator


@dataclass(frozen=True)
class TrainingContext:
    model: PeftModel
    processor: ProcessorAssets
    trainer: Seq2SeqTrainer
    collator: TrainingCollator
    train_dataset: AudioDataset
    model_config: ModelConfig
    selection: DataSelection
    settings: TrainingSettings


def verify_baselines(model: ModelConfig, data: DataSelection, settings: TrainingSettings) -> None:
    root = Path("outputs/whisper-small-baseline-v1")
    actual_versions = (
        str(torch.__version__),
        importlib.metadata.version("transformers"),
        importlib.metadata.version("opencc-python-reimplemented"),
    )
    for split in ("dev", "test"):
        summary = BaselineSummary.model_validate_json((root / split / "summary.json").read_text())
        expected = data.validation_samples if split == "dev" else data.test_samples
        recorded_versions = (summary.run.torch_version, summary.run.transformers_version, summary.run.converter_version)
        if recorded_versions != actual_versions:
            raise ValueError("当前推理和计分依赖版本与固定基线不符")
        if (
            summary.run.model != model
            or summary.run.data != data
            or summary.run.normalization_version != settings.normalization_version
            or summary.samples != expected
        ):
            raise ValueError("完整基线与当前模型、数据或计分协议不符")


def metric_function(processor: ProcessorAssets) -> Callable[[EvalPrediction], dict[str, float]]:
    pad_id = processor.tokenizer.pad_token_id
    if pad_id is None:
        raise ValueError("分词器缺少填充词元")

    def compute_metrics(evaluation: EvalPrediction) -> dict[str, float]:
        generated = evaluation.predictions
        if isinstance(generated, tuple):
            generated = generated[0]
        predictions = torch.as_tensor(generated, dtype=torch.long)
        labels = torch.as_tensor(evaluation.label_ids, dtype=torch.long).clone()
        if predictions.ndim != 2 or labels.ndim != 2:
            raise ValueError("评估必须返回词元序列与对应标签")
        labels[labels == -100] = pad_id
        hypotheses = processor.batch_decode(predictions, skip_special_tokens=True)
        references = processor.batch_decode(labels, skip_special_tokens=True)
        score = aggregate_scores(
            character_errors(reference, hypothesis)
            for reference, hypothesis in zip(references, hypotheses, strict=True)
        )
        return {"cer": score.cer}

    return compute_metrics


def prepare_training(settings: TrainingSettings) -> TrainingContext:
    if not settings.output_directory.resolve().is_relative_to(Path.cwd().resolve()):
        raise ValueError("训练输出必须位于当前项目内")
    model_config = load_model_config(settings.model_config_path)
    selection = load_selection(settings.data_config_path)
    verify_baselines(model_config, selection, settings)
    train_records = load_split(selection, "train")
    validation_records = load_split(selection, "dev")
    runtime = WhisperRuntime(model_config)
    torch.manual_seed(settings.seed)
    adapter = LoraConfig(
        r=settings.rank,
        lora_alpha=settings.alpha,
        lora_dropout=settings.dropout,
        target_modules=list(settings.target_modules),
        bias="none",
        task_type=None,
    )
    model = cast(PeftModel, get_peft_model(runtime.model, adapter))
    model.peft_config["default"].base_model_name_or_path = model_config.repo_id
    model.peft_config["default"].revision = model_config.revision
    runtime.model.config.use_cache = False
    runtime.model.generation_config.use_cache = True
    checkpoint_options: dict[str, bool] = {"use_reentrant": False}
    runtime.model.gradient_checkpointing_enable(gradient_checkpointing_kwargs=checkpoint_options)
    max_tokens = int(runtime.model.config.max_target_positions)
    train_dataset = AudioDataset(train_records, selection.manifest.parent, runtime.processor, max_tokens)
    validation_dataset = AudioDataset(validation_records, selection.manifest.parent, runtime.processor, max_tokens)
    collator = TrainingCollator(int(runtime.model.config.decoder_start_token_id))
    args = Seq2SeqTrainingArguments(
        output_dir=str(settings.output_directory),
        per_device_train_batch_size=settings.micro_batch_size,
        per_device_eval_batch_size=4,
        gradient_accumulation_steps=settings.gradient_accumulation_steps,
        learning_rate=settings.learning_rate,
        num_train_epochs=float(settings.epochs),
        warmup_ratio=settings.warmup_ratio,
        weight_decay=settings.weight_decay,
        fp16=settings.fp16,
        bf16=settings.bf16,
        gradient_checkpointing=settings.gradient_checkpointing,
        gradient_checkpointing_kwargs=checkpoint_options,
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=2,
        load_best_model_at_end=True,
        metric_for_best_model="cer",
        greater_is_better=False,
        predict_with_generate=True,
        generation_config=runtime.model.generation_config,
        remove_unused_columns=False,
        label_names=["labels"],
        report_to=[],
        push_to_hub=False,
        seed=settings.seed,
        data_seed=settings.seed,
        logging_steps=10,
        logging_dir="logs/trainer",
        dataloader_num_workers=2,
        save_safetensors=True,
        optim="adamw_torch",
    )
    trainer = Seq2SeqTrainer(
        model=model,
        args=args,
        train_dataset=train_dataset,
        eval_dataset=validation_dataset,
        data_collator=cast(DataCollator, collator),
        compute_metrics=metric_function(runtime.processor),
        processing_class=cast(WhisperProcessor, runtime.processor),
    )
    return TrainingContext(
        model, runtime.processor, trainer, collator, train_dataset, model_config, selection, settings
    )
