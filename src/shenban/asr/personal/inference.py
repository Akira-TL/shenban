from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Literal, cast

from shenban.asr.config import ModelConfig
from shenban.records import Record


class PersonalInferenceTarget(Record):
    model: ModelConfig
    adapter_directory: Path
    device: Literal["cpu", "cuda"]
    model_version: str


def transcribe_personal(path: Path, target: PersonalInferenceTarget) -> str:
    from peft import PeftConfig, PeftModel, PeftType, get_peft_model_state_dict, set_peft_model_state_dict
    from safetensors import SafetensorError
    from safetensors.torch import load_file

    from shenban.asr.runtime import WhisperRuntime

    directory = target.adapter_directory.resolve(strict=True)
    if not (directory / "adapter_config.json").is_file() or not target.model.local_directory.is_dir():
        raise FileNotFoundError("本机缺少个人适配配置或其识别底座")
    try:
        config = PeftConfig.from_pretrained(str(directory), local_files_only=True)
    except (KeyError, TypeError) as error:
        raise ValueError("个人适配配置无法读取") from error
    if config.peft_type != PeftType.LORA:
        raise ValueError("个人识别需要 LoRA 适配权重")
    if config.base_model_name_or_path != target.model.repo_id or config.revision != target.model.revision:
        raise ValueError("个人适配权重依赖的底座身份或版本不符")
    try:
        weights = load_file(directory / "adapter_model.safetensors")
        runtime = WhisperRuntime(target.model, device=target.device)
    except SafetensorError as error:
        raise ValueError("个人识别模型权重无法读取") from error

    config.inference_mode = True
    adapter = PeftModel(runtime.model, config)
    export_weights = cast(Callable[..., Mapping[str, object]], get_peft_model_state_dict)
    if not weights or weights.keys() != export_weights(adapter, save_embedding_layers=False).keys():
        raise ValueError("个人适配权重与底座的适配层不匹配")
    set_peft_model_state_dict(adapter, weights)
    adapter.eval()
    (text,) = runtime.transcribe([path]).texts
    return text
