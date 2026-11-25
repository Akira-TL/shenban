from pathlib import Path

from pydantic import BaseModel, ConfigDict

from shenban.asr.config import ModelConfig
from shenban.asr.data import DataSelection
from shenban.asr.training.config import TrainingSettings
from shenban.records import Record


class TrainingResult(Record):
    settings: TrainingSettings
    global_step: int
    training_loss: float
    selected_checkpoint: str | None
    adapter_directory: Path


class NativeHistoryEvent(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    step: int = 0
    epoch: float | None = None
    loss: float | None = None
    grad_norm: float | None = None
    learning_rate: float | None = None
    eval_loss: float | None = None
    eval_cer: float | None = None
    train_runtime: float | None = None
    train_loss: float | None = None


class NativeTrainerState(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    global_step: int
    epoch: float | None
    max_steps: int
    best_metric: float | None
    best_model_checkpoint: str | None
    log_history: tuple[NativeHistoryEvent, ...]


class EpochEvaluation(Record):
    step: int
    epoch: float
    loss: float
    cer: float


class TrainingEvidence(Record):
    result: TrainingResult
    model: ModelConfig
    data: DataSelection
    completed_epochs: float
    selected_checkpoint_step: int
    selected_validation_cer: float
    validation_history: tuple[EpochEvaluation, ...]
    training_seconds: float
    logged_nonfinite_gradient_steps: tuple[int, ...]
    trained_adapter_reloaded: bool
    best_checkpoint_reloaded: bool
