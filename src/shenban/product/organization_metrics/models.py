from uuid import UUID

from shenban.product.errors import ApiModel
from shenban.product.overview.models import Metric, MetricPeriod
from shenban.product.trends.models import Granularity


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
