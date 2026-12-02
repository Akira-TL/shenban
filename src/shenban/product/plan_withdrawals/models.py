from typing import Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, Field, StrictInt

from shenban.product.contents.models import Instant, normalized
from shenban.product.errors import ApiModel

WithdrawalState = Literal["queued", "succeeded", "failed"]
WithdrawalFailure = Literal["AUTHORITY_CHANGED", "WITHDRAWAL_FAILED"]


class WithdrawPlan(ApiModel):
    effective_at: Instant
    reason: Annotated[str, Field(min_length=1, max_length=500), BeforeValidator(normalized)]
    expected_revision: Annotated[StrictInt, Field(ge=1, le=2**63 - 1)]


class WithdrawalAccepted(ApiModel):
    withdrawal_id: UUID


class WithdrawalResult(ApiModel):
    withdrawal_id: UUID
    plan_version_id: UUID
    child_id: UUID
    status: WithdrawalState
    effective_at: Instant
    reason: str
    withdrawn_count: Annotated[int, Field(ge=0)] | None
    failure_code: WithdrawalFailure | None
