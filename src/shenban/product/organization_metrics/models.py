from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import Field

from shenban.product.assessment_scales.models import CapabilityMetric
from shenban.product.errors import ApiModel
from shenban.product.overview.models import Metric, MetricPeriod
from shenban.product.trends.models import Granularity


class CapabilitySummary(ApiModel):
    value: float
    sample_count: int
    report_count: int
    child_count: int


class CapabilityPoint(CapabilitySummary):
    start: date
    end: date
    report_version_id: UUID | None


class CapabilitySeries(ApiModel):
    metric: CapabilityMetric
    scale_version_id: UUID
    scale_version: int
    scale_title: str
    aggregation: Literal["mean", "sum"]
    calculation_version: Literal["arithmetic-mean-per-report-v1"] | None = Field(
        default=None, exclude_if=lambda version: version is None
    )
    summary: CapabilitySummary | None = Field(default=None, exclude_if=lambda summary: summary is None)
    points: tuple[CapabilityPoint, ...]


class OrganizationMetricBucket(ApiModel):
    period: MetricPeriod
    metrics: tuple[Metric, ...]


class OrganizationMetrics(ApiModel):
    org_id: UUID
    group_id: UUID | None
    child_id: UUID | None = None
    period: MetricPeriod
    granularity: Granularity
    authorized_child_count: int
    in_training_child_count: int
    active_plan_count: int | None
    open_collaboration_count: int | None = None
    metrics: tuple[Metric, ...]
    series: tuple[OrganizationMetricBucket, ...]
    capability_series: tuple[CapabilitySeries, ...] = Field(default=(), exclude_if=lambda series: not series)
