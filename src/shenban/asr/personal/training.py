from dataclasses import dataclass
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from typing import cast

import torch
from peft import LoraConfig, LoraModel, PeftModel, get_peft_model
from torch import Tensor

from shenban.asr.personal.contracts import PersonalPhase, PersonalRun
from shenban.asr.personal.files import RunAudio, publish
from shenban.asr.runtime import WhisperRuntime
from shenban.asr.training.data import ModelBatch, TrainingCollator, TrainingExample
from shenban.preparation import prepare_audio


@dataclass(frozen=True)
class TrainingClip:
    path: Path
    labels: Tensor


def training_clips(runtime: WhisperRuntime, recordings: tuple[RunAudio, ...]) -> list[TrainingClip]:
    clips = []
    for recording in recordings:
        if recording.sample.split != "train":
            continue
        text = " ".join(recording.sample.reference.replace("<p>", " ").split())
        tokens = cast(Tensor, runtime.processor.tokenizer(text, return_tensors="pt").input_ids)[0]
        if tokens.numel() - 1 > runtime.model.config.max_target_positions:
            raise ValueError("训练参考文本超过模型词元容量")
        clips.append(TrainingClip(recording.path, tokens))
    return clips


def training_batch(runtime: WhisperRuntime, collator: TrainingCollator, clip: TrainingClip) -> ModelBatch:
    audio = prepare_audio(clip.path.read_bytes())
    features = runtime.processor.feature_extractor(
        audio.signal, sampling_rate=audio.sample_rate, return_tensors="pt", return_attention_mask=True
    )
    example = TrainingExample(
        cast(Tensor, features.input_features)[0], cast(Tensor, features.attention_mask)[0], clip.labels
    )
    batch = collator([example])
    return ModelBatch(
        input_features=batch["input_features"].to(runtime.device, dtype=runtime.model.dtype),
        attention_mask=batch["attention_mask"].to(runtime.device),
        labels=batch["labels"].to(runtime.device),
    )


def save_adapter(directory: Path, model: PeftModel) -> None:
    with TemporaryDirectory(prefix=".adapter-", dir=directory) as staging:
        adapter = Path(staging) / "adapter"
        model.save_pretrained(str(adapter), safe_serialization=True, save_embedding_layers=False)
        (adapter / "README.md").unlink(missing_ok=True)
        if not all((adapter / name).is_file() for name in ("adapter_model.safetensors", "adapter_config.json")):
            raise RuntimeError("未生成完整的适配产物")
        adapter.rename(directory / "adapter")


def train(directory: Path, runtime: WhisperRuntime, request: PersonalRun, recordings: tuple[RunAudio, ...]) -> int:
    clips = training_clips(runtime, recordings)
    collator = TrainingCollator(int(runtime.model.config.decoder_start_token_id))
    torch.manual_seed(request.seed)
    config = LoraConfig(r=request.rank, lora_alpha=request.rank, target_modules=["q_proj", "v_proj"], bias="none")
    model = cast(PeftModel, get_peft_model(runtime.model, config))
    config.base_model_name_or_path = request.model.repo_id
    config.revision = request.model.revision
    runtime.model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.train()

    parameters = [parameter for parameter in model.parameters() if parameter.requires_grad]
    optimizer = torch.optim.AdamW(parameters, lr=request.learning_rate, weight_decay=0)
    order = list(range(len(clips)))
    random = Random(request.seed)
    completed = 0
    for step in range(request.steps):
        offset = step % len(order)
        if offset == 0:
            random.shuffle(order)
        batch = training_batch(runtime, collator, clips[order[offset]])
        optimizer.zero_grad(set_to_none=True)
        if completed == 0:
            publish(directory, "phase.json", PersonalPhase(phase="training"))
        loss = cast(Tensor | None, model(**batch, use_cache=False).loss)
        if loss is None or not torch.isfinite(loss).item():
            raise RuntimeError("训练损失无效")
        torch.autograd.backward(loss)
        gradients = [parameter.grad for parameter in parameters if parameter.grad is not None]
        if not gradients:
            raise RuntimeError("未得到适配参数梯度")
        torch.nn.utils.get_total_norm(gradients, error_if_nonfinite=True)
        optimizer.step()
        completed += 1

    if not all(parameter.isfinite().all().item() for parameter in parameters):
        raise RuntimeError("适配参数包含非有限值")
    save_adapter(directory, model)
    cast(LoraModel, model.base_model).unload()
    runtime.model.gradient_checkpointing_disable()
    return completed
