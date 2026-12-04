from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.errors import ApiModel
from shenban.product.training_tasks.models import TaskInstance

MetricKey = Literal["trainingCompletionRate", "trainingDuration", "pronunciationClarity", "expressionAbility"]
MissingReason = Literal["NO_SCHEDULE", "NO_DURATION_DATA", "ASSESSMENT_UNAVAILABLE"]
ASSESSMENT_KEYS: tuple[MetricKey, ...] = ("pronunciationClarity", "expressionAbility")


class MetricPeriod(ApiModel):
    start: date
    end: date
    timezone: str


class Metric(ApiModel):
    key: MetricKey
    value: float | int | None
    unit: Literal["percent", "ms", "score"]
    sample_count: int
    period: MetricPeriod
    calculation_version: str | None
    updated_at: AwareDatetime
    reason: MissingReason | None = None
    numerator: int | None = None
    denominator: int | None = None


class ActivePlan(ApiModel):
    plan_version_id: UUID
    version: int
    goal: str


class ChildOverview(ApiModel):
    child_id: UUID
    period: MetricPeriod
    today: date
    metrics: tuple[Metric, ...]
    active_plan: ActivePlan | None
    today_tasks: tuple[TaskInstance, ...]
    recent_report_id: UUID | None = None
    report_status: Literal["available", "unavailable"] = "unavailable"
    updated_at: AwareDatetime
    stale: Literal[False] = False
