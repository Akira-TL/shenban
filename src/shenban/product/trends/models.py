from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from shenban.product.assessment_scales.models import CapabilityMetric
from shenban.product.errors import ApiModel
from shenban.product.overview.models import Metric, MetricKey, MetricPeriod

Granularity = Literal["day", "week", "month"]
ComparisonReason = Literal[
    "CURRENT_UNAVAILABLE", "BASELINE_UNAVAILABLE", "BASELINE_ZERO", "BASELINE_NEGATIVE", "FUTURE_WINDOW"
]


class AssessmentSource(ApiModel):
    metric: CapabilityMetric
    scale_version_id: UUID
    scale_version: int
    scale_title: str
    method: Literal["mean", "sum"]


class TrendMetric(Metric):
    assessment_source: AssessmentSource | None = Field(default=None, exclude_if=lambda value: value is None)
    report_count: int | None = Field(default=None, exclude_if=lambda value: value is None)


class MetricComparison(ApiModel):
    key: MetricKey
    current: TrendMetric
    baseline: TrendMetric | None
    delta: float | int | None = None
    delta_unit: Literal["percentage_points", "ms", "score"] | None = None
    growth_percent: float | None = None
    reason: ComparisonReason | None = None


class ChildTrends(ApiModel):
    child_id: UUID
    today: date
    period: MetricPeriod
    granularity: Granularity
    series: tuple[TrendMetric, ...]
    comparison: tuple[MetricComparison, ...]
    updated_at: AwareDatetime
    report_version_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
