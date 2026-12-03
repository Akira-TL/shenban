from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field, StrictInt, model_validator

from shenban.product.contents.models import normalized
from shenban.product.errors import ApiModel

OffsetMs = Annotated[StrictInt, Field(ge=0, le=2**53 - 1)]
SessionStatus = Literal["active", "completed", "cancelled"]
AttemptStatus = Literal["valid", "unscored", "invalid", "skipped"]
WordBlockSelection = Annotated[tuple[UUID, ...], Field(min_length=1, max_length=2000)]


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
    practice_deadline_at: AwareDatetime | None = None
    active_intervals: tuple[ActiveInterval, ...]
    ended_at: AwareDatetime | None
    effective_duration_ms: int
    status: SessionStatus
    revision: int


class ScenarioSession(ApiModel):
    session: TrainingSession
    title: str | None


class SubmitAttempt(ApiModel):
    attempt_id: UUID
    item_id: UUID
    recording_id: UUID | None = None
    failed_recording_job_id: UUID | None = None
    answer: Annotated[str, BeforeValidator(normalized), Field(min_length=1, max_length=2000)] | None = None
    word_block_ids: WordBlockSelection | None = Field(default=None, exclude_if=lambda value: value is None)
    action: Literal["record", "skip"] = "record"
    active_intervals: Annotated[tuple[ActiveInterval, ...], Field(max_length=256)]

    @model_validator(mode="after")
    def check_skip(self) -> Self:
        if self.action == "skip" and any(
            (self.recording_id, self.failed_recording_job_id, self.answer, self.word_block_ids)
        ):
            raise ValueError("跳过题目时无需提供录音、答案或词块")
        if self.failed_recording_job_id is not None and any((self.recording_id, self.answer, self.word_block_ids)):
            raise ValueError("提供录音失败回执时无需提交有效录音或答案")
        if self.word_block_ids is not None and self.answer is not None:
            raise ValueError("提交词块时由服务端按顺序拼接答案")
        return self


class TrainingAttempt(ApiModel):
    attempt_id: UUID
    training_session_id: UUID
    child_id: UUID
    task_instance_id: UUID | None
    content_version_id: UUID
    item_id: UUID
    recording_id: UUID | None
    failed_recording_job_id: UUID | None
    answer: str | None = Field(default=None, exclude_if=lambda value: value is None, repr=False)
    word_block_ids: WordBlockSelection | None = Field(default=None, exclude_if=lambda value: value is None)
    score: float | None = None
    score_version: UUID | None = None
    status: AttemptStatus
    reasons: tuple[str, ...]
    active_intervals: tuple[ActiveInterval, ...]
    scoring_job_id: UUID | None = None
