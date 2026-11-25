from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from shenban.asr.config import ModelConfig
from shenban.asr.training.records import TrainingResult
from shenban.records import Record


class AdapterMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, allow_inf_nan=False)
    base_model_name_or_path: str
    revision: str | None
    peft_type: Literal["LORA"] = "LORA"
    r: int = Field(ge=1)
    lora_alpha: int = Field(ge=1)
    lora_dropout: float = Field(ge=0, lt=1)
    target_modules: frozenset[str]
    bias: Literal["none"] = "none"


class TrainedAdapter(Record):
    directory: Path
    result_path: Path
    training: TrainingResult
    metadata: AdapterMetadata


def load_trained_adapter(directory: Path, model: ModelConfig) -> TrainedAdapter:
    result_path = directory.parent / "result.json"
    result = TrainingResult.model_validate_json(result_path.read_text())
    if result.global_step <= 0:
        raise ValueError("训练步数必须大于零，不能把初始格式检查当作适配模型")
    if result.selected_checkpoint is None:
        raise ValueError("训练没有记录最佳验证检查点")
    selected = Path(result.selected_checkpoint)
    if not selected.is_dir():
        raise ValueError("最佳验证检查点不存在")
    if directory.resolve() not in (result.adapter_directory.resolve(), selected.resolve()):
        raise ValueError("只能评估正式导出或最佳验证检查点，不能依据测试选择其他权重")
    if result.settings.output_directory.resolve() != directory.parent.resolve():
        raise ValueError("适配路径不属于记录中的实验目录")
    metadata = AdapterMetadata.model_validate_json((directory / "adapter_config.json").read_text())
    if metadata.base_model_name_or_path != model.repo_id or metadata.revision != model.revision:
        raise ValueError("适配权重依赖的底座身份或版本不符")
    settings = result.settings
    if (
        metadata.r != settings.rank
        or metadata.lora_alpha != settings.alpha
        or metadata.lora_dropout != settings.dropout
        or metadata.target_modules != frozenset(settings.target_modules)
    ):
        raise ValueError("适配权重配置与实际训练记录不符")
    if not (directory / "adapter_model.safetensors").is_file():
        raise ValueError("没有找到已训练的适配权重")
    return TrainedAdapter(directory=directory, result_path=result_path, training=result, metadata=metadata)
