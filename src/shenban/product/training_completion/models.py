from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictInt

from shenban.product.contents.models import Instant
from shenban.product.errors import ApiModel
from shenban.product.rewards.models import TrainingRewardStatus

Revision = Annotated[StrictInt, Field(ge=1, le=2**63 - 1)]


class CompleteTraining(ApiModel):
    operation_id: UUID
    expected_revision: Revision
    ended_at: Instant


class TrainingSummary(ApiModel):
    effective_duration_ms: int
    completed_item_count: int
    required_item_count: int
    skipped_item_count: int
    consecutive_training_days: int
    completed_on: date


class CompletionReceipt(ApiModel):
    completion_event_id: UUID
    training_session_id: UUID
    child_id: UUID
    task_instance_id: UUID | None
    content_version_id: UUID
    task_status: Literal["completed"] | None
    reward_status: TrainingRewardStatus
    ended_at: Instant
    summary: TrainingSummary


class TrainingFootprints(ApiModel):
    child_id: UUID
    local_date: date
    consecutive_training_days: int
    completed_today: int
    completions: tuple[CompletionReceipt, ...]


class TrainingHistoryEntry(ApiModel):
    completion_event_id: UUID
    ended_at: Instant
    completed_on: date
    kind: Literal["plan", "free"]
    effective_duration_ms: int
    completed_item_count: int
    skipped_item_count: int


class StaffTrainingHistory(ApiModel):
    child_id: UUID
    org_id: UUID
    timezone: str
    entries: tuple[TrainingHistoryEntry, ...]
