from pathlib import Path
from typing import Literal

import torch

from shenban.api.models import ModelChoice, Recognition
from shenban.asr.config import load_model_config
from shenban.asr.personal.inference import PersonalInferenceTarget, transcribe_personal
from shenban.asr.runtime import WhisperRuntime
from shenban.asr.training.artifacts import load_trained_adapter
from shenban.asr.training.config import load_training_settings


class WhisperRecognizer:
    def __init__(self) -> None:
        self.config = load_model_config()
        self.training = load_training_settings()
        self.device: Literal["cpu", "cuda"] = "cuda" if torch.cuda.is_available() else "cpu"
        self.baseline: WhisperRuntime | None = None
        self.adapted: WhisperRuntime | None = None

    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        identity = f"{self.config.repo_id}@{self.config.revision}"
        if model == "baseline":
            if self.baseline is None:
                self.baseline = WhisperRuntime(self.config, device=self.device)
            runtime = self.baseline
        else:
            if self.adapted is None:
                loaded_adapter = load_trained_adapter(self.training.output_directory / "adapter", self.config)
                self.adapted = WhisperRuntime(self.config, device=self.device, adapter=loaded_adapter)
            runtime = self.adapted
            adapter = runtime.adapter
            if adapter is None or adapter.training.selected_checkpoint is None:
                raise ValueError("适配模型没有可追踪的最佳检查点")
            selected = Path(adapter.training.selected_checkpoint).name
            identity = f"{adapter.training.settings.version}@{selected};base={identity}"
        batch = runtime.transcribe([path])
        if len(batch.texts) != 1:
            raise RuntimeError("单条识别没有返回唯一结果")
        return Recognition(text=batch.texts[0], model_version=identity)

    def recognize_personal(self, path: Path, target: PersonalInferenceTarget) -> Recognition:
        return Recognition(text=transcribe_personal(path, target), model_version=target.model_version)
