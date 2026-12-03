from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, Field, StrictInt, field_validator

from shenban.product.contents.models import Digest, Instant, normalized
from shenban.product.errors import ApiModel
from shenban.product.plan_withdrawals.models import WithdrawalResult
from shenban.product.plans.models import DateField, PlanVersion, PublicationReceipt

Revision = Annotated[StrictInt, Field(ge=0, le=2**53 - 1)]
Targets = Annotated[tuple[UUID, ...], Field(min_length=1, max_length=100)]
OperationKind = Literal["publish", "retry", "withdraw"]
AttemptState = Literal[
    "pending", "published", "failed", "withdrawing", "withdrawn", "withdrawal_failed", "withdrawal_unknown"
]
BatchState = Literal["processing", "completed", "completed_with_errors", "unknown"]
DispatchState = Literal["scheduled", "requires_resume", "settled"]


def unique_targets(value: tuple[UUID, ...]) -> tuple[UUID, ...]:
    if len(set(value)) != len(value):
        raise ValueError("儿童编号不得重复")
    return tuple(sorted(value))


class Selection(ApiModel):
    template_plan_version_id: UUID
    group_id: UUID | None = None
    target_child_ids: Targets
    effective_at: Instant

    _unique_targets = field_validator("target_child_ids")(unique_targets)


class PublishBatch(Selection):
    expected_revisions: Annotated[dict[UUID, Revision], Field(min_length=1, max_length=100)]
    preview_hash: Digest


class Action(ApiModel):
    child_ids: Targets
    expected_revision: Revision

    _unique_targets = field_validator("child_ids")(unique_targets)


class RetryPreview(Action):
    effective_at: Instant


class RetryBatch(Action):
    preview_hash: Digest | None = None


class WithdrawBatch(Action):
    effective_at: Instant | None = None
    reason: Annotated[str, Field(min_length=1, max_length=500), BeforeValidator(normalized)]


class TargetSchedule(ApiModel):
    version: int
    timezone: str
    effective_at: Instant
    coverage_start: DateField
    coverage_end: DateField


class FrozenTarget(ApiModel):
    child_id: UUID
    item_id: UUID
    expected_revision: Revision
    requested_at: Instant
    guard: Digest
    publication_policy_binding: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    schedule: TargetSchedule | None = None
    error_code: str | None = None


class PreviewTarget(ApiModel):
    child_id: UUID
    nickname: str
    expected_revision: Revision
    schedule: TargetSchedule | None
    error_code: str | None


class BatchPreview(ApiModel):
    preview_hash: Digest
    template: PlanVersion
    group_id: UUID | None
    effective_at: Instant
    expected_revisions: dict[UUID, Revision]
    targets: tuple[PreviewTarget, ...]


class Accepted(ApiModel):
    batch_id: UUID
    batch_operation_id: UUID


class BatchSummary(ApiModel):
    batch_id: UUID
    org_id: UUID
    group_id: UUID | None
    created_at: datetime
    effective_at: Instant
    revision: Revision


class Attempt(ApiModel):
    item_id: UUID
    child_id: UUID | None
    nickname: str | None
    status: AttemptState
    error_code: str | None
    failure_event_id: UUID | None = None
    plan_version_id: UUID | None = None
    publication: PublicationReceipt | None = None
    withdrawal: WithdrawalResult | None = None


class Operation(ApiModel):
    batch_operation_id: UUID
    kind: OperationKind
    created_at: datetime
    pending: bool
    dispatch_state: DispatchState
    results: tuple[Attempt, ...]


class BatchDetail(BatchSummary):
    template_snapshot: PlanVersion | None
    target_child_ids: tuple[UUID, ...]
    status: BatchState
    results: tuple[Attempt, ...]
    operations: tuple[Operation, ...]
