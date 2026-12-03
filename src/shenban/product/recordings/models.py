from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, field_validator, model_validator

from shenban.product.children.models import ConsentPurpose
from shenban.product.errors import ApiModel
from shenban.product.grants.access import ChildResource, GrantPermit
from shenban.product.grants.models import DataOrigin
from shenban.product.recordings.limits import MIN_DURATION_MS, RECOGNITION_DURATION_MS


class SyntheticRecordingInput(ApiModel):
    input_path: Annotated[Path, Field(repr=False)]
    child_id: UUID
    actor_id: UUID
    purpose: ConsentPurpose
    retention_until: AwareDatetime
    operation_id: UUID

    @field_validator("input_path")
    @classmethod
    def explicit_path(cls, value: Path) -> Path:
        if ".." in value.parts:
            raise ValueError("输入路径不能包含上级目录跳转")
        return value.absolute()

    @field_validator("retention_until")
    @classmethod
    def utc_retention(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class RecordingView(ApiModel):
    recording_id: str
    child_id: str
    consent_ids: tuple[str, ...]
    purpose: ConsentPurpose
    mime: Literal["audio/wav"] = "audio/wav"
    byte_size: Annotated[StrictInt, Field(ge=44)]
    duration_ms: Annotated[StrictInt, Field(ge=MIN_DURATION_MS, le=RECOGNITION_DURATION_MS)]
    sample_rate: Literal[16000] = 16000
    channels: Literal[1] = 1
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    retention_until: AwareDatetime
    status: Literal["ready", "deleted"] = "ready"
    revision: Annotated[StrictInt, Field(ge=1)] = 1
    data_origin: DataOrigin
    fixture_provenance: Literal["synthetic-square-wave-400hz-v1"] | None = None
    media_path: str
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: str

    @model_validator(mode="after")
    def fixture_requires_synthetic_origin(self) -> Self:
        if self.data_origin == "real" and self.fixture_provenance is not None:
            raise ValueError("正式录音不能标记为合成测试音")
        return self


@dataclass(frozen=True)
class RecordingRecord:
    view: RecordingView
    device: int
    inode: int
    modified_ns: int
    assessment_id: str | None = None

    def resource(self, now: datetime) -> ChildResource:
        return ChildResource(
            self.view.recording_id,
            self.view.child_id,
            self.view.data_origin,
            self.view.status == "ready" and self.view.retention_until > now,
        )


@dataclass(frozen=True)
class RecordingAuthorization:
    record: RecordingRecord
    permit: GrantPermit = field(repr=False)
