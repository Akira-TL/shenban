from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Group = Literal["Control", "Uncontrol"]
Split = Literal["train", "dev", "test"]
Subset = Literal["main", "enrollment", "eval"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class AudioStats(Record):
    sample_rate: int = Field(ge=1)
    channels: int = Field(ge=1)
    sample_width: int = Field(ge=1)
    frames: int = Field(ge=1)
    duration_seconds: float = Field(gt=0)
    rms_dbfs: float | None
    peak: float = Field(ge=0, le=1)
    zero_sample_ratio: float = Field(ge=0, le=1)
    clipped_sample_ratio: float = Field(ge=0, le=1)
    low_energy_frame_ratio: float = Field(ge=0, le=1)


class Transcript(Record):
    sample_id: str
    text: str
    member: str
    line: int = Field(ge=1)


class Sample(Record):
    dataset_version: str = "mdsc-audit-v1"
    group: Group
    split: Split
    subset: Subset
    speaker_id: str
    sample_id: str
    outer_member: str
    audio_member: str
    audio_path: str | None
    transcript: Transcript | None
    intelligibility: float | None = Field(default=None, ge=0, le=100)
    audio: AudioStats | None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def eligible(self) -> bool:
        return not self.errors and self.transcript is not None and self.audio_path is not None


class Finding(Record):
    code: str
    location: str
    detail: str


class Partition(Record):
    group: Group
    split: Split
    subset: Subset
    samples: int
    speakers: tuple[str, ...]
    duration_seconds: float
    eligible: int


class Speaker(Record):
    group: Group
    speaker_id: str
    split: Split
    samples: int
    duration_seconds: float
    intelligibility: float | None


class AuditSummary(Record):
    dataset_version: str = "mdsc-audit-v1"
    archive_name: str
    archive_bytes: int
    samples: int
    eligible: int
    duration_seconds: float
    ignored_files: int
    transcript_rows: int
    unique_reference_texts: int
    partitions: tuple[Partition, ...]
    speakers: tuple[Speaker, ...]
    findings: tuple[Finding, ...]


class PreparedSample(Record):
    dataset_version: str = "mdsc-prepared-v1"
    sample_id: str
    speaker_id: str
    group: Group
    split: Split
    subset: Subset
    audio_path: str
    sample_rate: Literal[16000] = 16000
    duration_seconds: float = Field(gt=0, le=30)
    reference_text: str = Field(min_length=1)
    training_text: str = Field(min_length=1)
    annotation_source: Literal["publisher_transcript"] = "publisher_transcript"
    intelligibility: float | None
    processing: tuple[str, ...]


class PreparationSummary(Record):
    dataset_version: str = "mdsc-prepared-v1"
    source_dataset_version: str
    prepared: int
    repaired_headers: int
    downmixed: int
    excluded: tuple[str, ...]
    training_speakers: tuple[str, ...]
    validation_speakers: tuple[str, ...]
    test_speakers: tuple[str, ...]
