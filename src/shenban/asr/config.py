from pathlib import Path
from typing import Literal

from pydantic import Field

from shenban.records import Record


class ModelConfig(Record):
    repo_id: Literal["openai/whisper-small"] = "openai/whisper-small"
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    local_directory: Path = Path("models/whisper-small")
    license_id: Literal["apache-2.0"] = "apache-2.0"
    language: Literal["zh"] = "zh"
    task: Literal["transcribe"] = "transcribe"
    max_new_tokens: int = Field(default=128, ge=1, le=440)
    num_beams: Literal[1] = 1
    precision: Literal["fp32_weights_fp16_compute"] = "fp32_weights_fp16_compute"
    seed: int = 20261125


def load_model_config(path: Path = Path("configs/whisper-small.json")) -> ModelConfig:
    return ModelConfig.model_validate_json(path.read_text())
