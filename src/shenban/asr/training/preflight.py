import argparse
import math
from pathlib import Path
from typing import Literal, cast

import torch
from peft import PeftModel
from torch import Tensor
from torch.utils.data import Subset
from transformers import WhisperForConditionalGeneration
from transformers.modeling_outputs import Seq2SeqLMOutput

from shenban.asr.config import ModelConfig
from shenban.asr.data import DataSelection
from shenban.asr.training.config import TrainingSettings, load_training_settings
from shenban.asr.training.data import ModelBatch
from shenban.asr.training.engine import prepare_training
from shenban.records import Record


class PreflightReport(Record):
    status: Literal["passed"] = "passed"
    settings: TrainingSettings
    model: ModelConfig
    data: DataSelection
    training_samples: int
    validation_samples: int
    maximum_training_tokens: int
    checked_sample_id: str
    feature_shape: tuple[int, ...]
    label_shape: tuple[int, ...]
    total_parameters: int
    trainable_parameters: int
    trainable_tensors: int
    gradient_tensors: int
    nonzero_gradient_tensors: int
    gradients_finite: bool
    loss: float
    backward_peak_gpu_bytes: int
    adapter_roundtrip_loss: float
    trainer_evaluation_loss: float
    trainer_evaluation_cer: float
    adapter_artifact_kind: Literal["untrained_format_check"] = "untrained_format_check"
    optimizer_created: Literal[False] = False
    optimizer_steps: Literal[0] = 0
    trainer_started: Literal[False] = False


def run_preflight(settings: TrainingSettings, output: Path) -> PreflightReport:
    context = prepare_training(settings)
    if context.trainer.optimizer is not None:
        raise RuntimeError("预检不应创建优化器")
    encoded = context.processor.tokenizer(
        [record.training_text for record in context.train_dataset.records], return_tensors=None
    )
    token_ids = cast(list[list[int]], encoded.input_ids)
    lengths = [len(tokens) - 1 for tokens in token_ids]
    if max(lengths) > context.train_dataset.max_tokens:
        raise ValueError("训练目标超过模型容量，禁止静默截断")
    indices = sorted(range(len(lengths)), key=lengths.__getitem__, reverse=True)[: settings.micro_batch_size]
    index = indices[0]
    cpu_batch = context.collator([context.train_dataset[item] for item in indices])
    batch = ModelBatch(
        input_features=cpu_batch["input_features"].to("cuda"),
        attention_mask=cpu_batch["attention_mask"].to("cuda"),
        labels=cpu_batch["labels"].to("cuda"),
    )
    model = context.model
    trainable = [(name, parameter) for name, parameter in model.named_parameters() if parameter.requires_grad]
    if not trainable or any("lora_" not in name for name, _ in trainable):
        raise ValueError("必须仅有 LoRA 参数可训练")
    model.train()
    model.zero_grad(set_to_none=True)
    torch.cuda.reset_peak_memory_stats()
    with torch.autocast("cuda", dtype=torch.float16):
        prediction = cast(Seq2SeqLMOutput, model(**batch))
    loss = prediction.loss
    if loss is None or not bool(torch.isfinite(loss)):
        raise ValueError("前向传播没有产生有限损失")
    loss_value = float(loss.detach().item())
    torch.autograd.backward(loss)
    torch.cuda.synchronize()
    gradients: list[Tensor] = []
    for name, parameter in trainable:
        if parameter.grad is None:
            raise ValueError(f"适配参数没有梯度：{name}")
        gradients.append(parameter.grad)
    finite = all(bool(torch.isfinite(gradient).all()) for gradient in gradients)
    nonzero = sum(bool(torch.count_nonzero(gradient)) for gradient in gradients)
    if not finite or not nonzero:
        raise ValueError("适配梯度非有限或全部为零")
    peak = torch.cuda.max_memory_allocated()
    evaluation = context.trainer.evaluate(eval_dataset=Subset(context.train_dataset, indices))
    if not math.isfinite(evaluation["eval_loss"]) or not math.isfinite(evaluation["eval_cer"]):
        raise ValueError("Trainer 验证与计分链没有产生有限结果")
    output.mkdir(parents=True, exist_ok=True)
    adapter_path = output / "untrained-adapter"
    model.save_pretrained(str(adapter_path), safe_serialization=True, save_embedding_layers=False)
    fresh_base = WhisperForConditionalGeneration.from_pretrained(
        str(context.model_config.local_directory),
        local_files_only=True,
        dtype=torch.float32,
        attn_implementation="sdpa",
    )
    loaded = PeftModel.from_pretrained(fresh_base, str(adapter_path), is_trainable=False).to("cuda").eval()
    with torch.inference_mode(), torch.autocast("cuda", dtype=torch.float16):
        reloaded = cast(Seq2SeqLMOutput, loaded(**batch))
    if reloaded.loss is None or not math.isfinite(float(reloaded.loss.item())):
        raise ValueError("初始适配权重不能完成重新加载后的前向传播")
    report = PreflightReport(
        settings=settings,
        model=context.model_config,
        data=context.selection,
        training_samples=len(context.train_dataset),
        validation_samples=context.selection.validation_samples,
        maximum_training_tokens=max(lengths),
        checked_sample_id=context.train_dataset.records[index].sample_id,
        feature_shape=tuple(batch["input_features"].shape),
        label_shape=tuple(batch["labels"].shape),
        total_parameters=sum(parameter.numel() for parameter in model.parameters()),
        trainable_parameters=sum(parameter.numel() for _, parameter in trainable),
        trainable_tensors=len(trainable),
        gradient_tensors=len(gradients),
        nonzero_gradient_tensors=nonzero,
        gradients_finite=finite,
        loss=loss_value,
        backward_peak_gpu_bytes=peak,
        adapter_roundtrip_loss=float(reloaded.loss.item()),
        trainer_evaluation_loss=evaluation["eval_loss"],
        trainer_evaluation_cer=evaluation["eval_cer"],
    )
    model.zero_grad(set_to_none=True)
    if context.trainer.optimizer is not None:
        raise RuntimeError("预检结束时仍不得有优化器")
    (output / "report.json").write_text(report.model_dump_json(indent=2) + "\n")
    return report


class Arguments(argparse.Namespace):
    config: Path
    output: Path


def main() -> None:
    parser = argparse.ArgumentParser(description="检查前后向与初始适配权重格式，不创建优化器或更新参数")
    parser.add_argument("--config", type=Path, default=Path("configs/training-lora.json"))
    parser.add_argument("--output", type=Path, default=Path("outputs/training-preflight"))
    args = parser.parse_args(namespace=Arguments())
    report = run_preflight(load_training_settings(args.config), args.output)
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
