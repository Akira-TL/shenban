import re
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BeforeValidator, Field, StrictInt, ValidationInfo, field_validator

from shenban.product.contents.models import Digest, Instant, normalized
from shenban.product.errors import ApiModel
from shenban.product.responses import ApiMeta, ApiReply

EditorSource = Literal["guardian", "therapist"]
PlanSource = Literal["guardian", "therapist", "batch"]
PlanStatus = Literal["draft", "published", "active", "superseded", "withdrawing", "withdrawn"]


def calendar_date(value: object) -> object:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return value
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    raise ValueError("日期须使用 YYYY-MM-DD 格式")


DateField = Annotated[date, BeforeValidator(calendar_date)]


class TaskInput(ApiModel):
    plan_task_id: UUID | None = None
    name: Annotated[str, Field(min_length=1, max_length=40), BeforeValidator(normalized)]
    content_version_id: UUID
    weekday_mask: Annotated[StrictInt, Field(ge=1, le=127)]
    days: Annotated[StrictInt, Field(ge=1, le=7)]
    minutes_per_day: Annotated[StrictInt, Field(ge=1, le=60)]
    completion_policy_id: UUID | None = None

    @field_validator("days")
    @classmethod
    def count_weekdays(cls, value: int, info: ValidationInfo) -> int:
        if (mask := info.data.get("weekday_mask")) is not None and value != mask.bit_count():
            raise ValueError("每周天数须与所选星期一致")
        return value


class DraftInput(ApiModel):
    goal: Annotated[str, Field(min_length=1, max_length=2000), BeforeValidator(normalized)]
    start_date: DateField
    end_date: DateField
    timezone: Annotated[str, Field(min_length=1, max_length=255)]
    tasks: tuple[TaskInput, ...]

    @field_validator("end_date")
    @classmethod
    def ordered_dates(cls, value: date, info: ValidationInfo) -> date:
        if (start := info.data.get("start_date")) is not None and value < start:
            raise ValueError("结束日期不得早于开始日期")
        return value

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("请使用有效的 IANA 时区") from None
        return value

    @field_validator("tasks")
    @classmethod
    def unique_tasks(cls, value: tuple[TaskInput, ...]) -> tuple[TaskInput, ...]:
        identifiers = tuple(task.plan_task_id for task in value if task.plan_task_id is not None)
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("任务标识不得重复")
        return value


class CreateDraft(DraftInput):
    derived_from: UUID | None = None


class ReplaceDraft(DraftInput):
    expected_revision: Annotated[StrictInt, Field(ge=1, le=2**63 - 1)]


class PlanTask(ApiModel):
    plan_task_id: UUID
    name: str
    content_version_id: UUID
    weekday_mask: int
    days: int
    minutes_per_day: int
    completion_policy_id: UUID


class PlanVersion(ApiModel):
    plan_id: UUID
    plan_version_id: UUID
    child_id: UUID
    version: int
    revision: int
    source: PlanSource
    author_id: UUID
    derived_from: UUID | None
    goal: str
    start_date: date
    end_date: date
    timezone: str
    tasks: tuple[PlanTask, ...]
    status: PlanStatus
    weekly_minutes: int
    delivery_id: UUID | None = None
    withdrawal_id: UUID | None = None


class PlanContext(ApiModel):
    child_id: UUID
    nickname: str
    timezone: str
    today: date
    can_edit: bool
    source: EditorSource | None


class PlanListMeta(ApiMeta):
    context: PlanContext


class PlanListReply(ApiReply[tuple[PlanVersion, ...]]):
    meta: PlanListMeta


class PublishPlan(ApiModel):
    expected_revision: Annotated[StrictInt, Field(ge=1, le=2**63 - 1)]
    effective_at: Instant
    preview_hash: Digest


class PublishPreview(ApiModel):
    plan_id: UUID
    draft_version_id: UUID
    child_id: UUID
    nickname: str
    revision: int
    next_version: int
    timezone: str
    today: date
    effective_date: date
    allowed_effective_dates: Annotated[tuple[DateField, ...], Field(min_length=1, max_length=2)] | None = Field(
        default=None, exclude_if=lambda dates: dates is None
    )
    effective_at: Instant
    coverage_start: date
    coverage_end: date
    weekly_minutes: int
    tasks: tuple[PlanTask, ...]
    preview_hash: Digest


class PublicationReceipt(ApiModel):
    plan_version_id: UUID
    version: int
    delivery_id: UUID
    effective_at: Instant
    scheduled_count: int
