from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, model_validator

from shenban.product.errors import ApiModel

OffsetMs = Annotated[StrictInt, Field(ge=0, le=2**53 - 1)]
SessionStatus = Literal["active", "completed", "cancelled"]


class ActiveInterval(ApiModel):
    start_ms: OffsetMs
    end_ms: OffsetMs

    @model_validator(mode="after")
    def check_bounds(self) -> Self:
        if self.end_ms <= self.start_ms:
            raise ValueError("活动区间的结束时间须晚于开始时间")
        return self


class StartSession(ApiModel):
    child_id: UUID
    task_instance_id: UUID | None = None
    content_version_id: UUID


class TrainingSession(ApiModel):
    training_session_id: UUID
    child_id: UUID
    task_instance_id: UUID | None
    content_version_id: UUID
    started_at: AwareDatetime
    active_intervals: tuple[ActiveInterval, ...]
    ended_at: AwareDatetime | None
    effective_duration_ms: int
    status: SessionStatus
    revision: int
