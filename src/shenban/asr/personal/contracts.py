from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from shenban.asr.config import ModelConfig
from shenban.asr.metrics import CharacterScore
from shenban.records import Record

PERSONAL_WINDOW_MS = 30_000


class PersonalAudio(Record):
    sample_id: UUID
    recording_id: UUID
    reference: str = Field(min_length=1)
    split: Literal["train", "validation", "test"]


class PersonalRun(Record):
    model: ModelConfig
    samples: tuple[PersonalAudio, ...]
    device: Literal["cpu", "cuda"]
    steps: int = Field(gt=0, strict=True)
    rank: int = Field(gt=0, strict=True)
    learning_rate: float = Field(gt=0, strict=True)
    seed: int = Field(ge=-(2**63), lt=2**64, strict=True)
    thread_count: int = Field(gt=0, strict=True)

    @model_validator(mode="after")
    def validate_splits(self) -> Self:
        if {sample.split for sample in self.samples} != {"train", "validation", "test"}:
            raise ValueError("训练、验证和测试各需独立录音")
        if len({sample.sample_id for sample in self.samples}) != len(self.samples):
            raise ValueError("样本编号重复")
        if len({sample.recording_id for sample in self.samples}) != len(self.samples):
            raise ValueError("录音编号重复")
        return self


class PersonalPhase(Record):
    phase: Literal["modeling", "training", "validating"]


class PairedScore(Record):
    before: CharacterScore
    after: CharacterScore
    sample_ids: tuple[UUID, ...] = Field(min_length=1)


class PersonalResult(Record):
    optimizer_steps: int = Field(gt=0, strict=True)
    validation: PairedScore
    test: PairedScore
