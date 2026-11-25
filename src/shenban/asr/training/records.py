from pathlib import Path

from shenban.asr.training.config import TrainingSettings
from shenban.records import Record


class TrainingResult(Record):
    settings: TrainingSettings
    global_step: int
    training_loss: float
    selected_checkpoint: str | None
    adapter_directory: Path
