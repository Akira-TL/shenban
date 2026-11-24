from pathlib import Path
from typing import Literal

from pydantic import Field

from shenban.records import Record


class TrainingSettings(Record):
    version: Literal["whisper-small-lora-v1"] = "whisper-small-lora-v1"
    purpose: Literal["noncommercial_research"] = "noncommercial_research"
    model_config_path: Path = Path("configs/whisper-small.json")
    data_config_path: Path = Path("configs/data-splits.json")
    output_directory: Path = Path("models/whisper-small-lora-v1")
    rank: int = Field(default=8, ge=1, le=64)
    alpha: int = Field(default=16, ge=1)
    dropout: float = Field(default=0.05, ge=0, lt=1)
    target_modules: tuple[Literal["q_proj", "v_proj"], ...] = ("q_proj", "v_proj")
    learning_rate: float = Field(default=0.0001, gt=0, le=0.01)
    epochs: int = Field(default=3, ge=1, le=20)
    micro_batch_size: int = Field(default=1, ge=1, le=4)
    gradient_accumulation_steps: int = Field(default=16, ge=1)
    warmup_ratio: float = Field(default=0.1, ge=0, lt=1)
    weight_decay: float = Field(default=0.01, ge=0)
    seed: int = Field(default=20261125, ge=0)
    gradient_checkpointing: Literal[True] = True
    fp16: Literal[True] = True
    bf16: Literal[False] = False
    normalization_version: Literal["cer-zh-v2"] = "cer-zh-v2"


def load_training_settings(path: Path = Path("configs/training-lora.json")) -> TrainingSettings:
    return TrainingSettings.model_validate_json(path.read_text())
