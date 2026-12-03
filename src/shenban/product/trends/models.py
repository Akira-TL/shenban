from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.errors import ApiModel
from shenban.product.overview.models import Metric, MetricKey, MetricPeriod

Granularity = Literal["day", "week", "month"]
ComparisonReason = Literal["CURRENT_UNAVAILABLE", "BASELINE_UNAVAILABLE", "BASELINE_ZERO", "FUTURE_WINDOW"]


class MetricComparison(ApiModel):
    key: MetricKey
    current: Metric
    baseline: Metric | None
    delta: float | int | None = None
    delta_unit: Literal["percentage_points", "ms", "score"] | None = None
    growth_percent: float | None = None
    reason: ComparisonReason | None = None


class ChildTrends(ApiModel):
    child_id: UUID
    today: date
    period: MetricPeriod
    granularity: Granularity
    series: tuple[Metric, ...]
    comparison: tuple[MetricComparison, ...]
    updated_at: AwareDatetime
