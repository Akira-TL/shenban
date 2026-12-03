from typing import Annotated, Literal, Self, get_args
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, model_validator

from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.ops_models.contracts import BoundedText, Count, Environment, Measure, PositiveCount
from shenban.product.scenes.models import Revision

Service = Literal["asr", "tts", "pronunciation", "training", "deployment", "product"]
Status = Literal["available", "unavailable"]
LogStatus = Literal["success", "failure", "cancelled"]
AlertStatus = Literal["pending", "firing", "acknowledged", "resolved"]
ErrorCode = Literal[
    "TIMEOUT",
    "UPSTREAM_UNAVAILABLE",
    "MODEL_UNAVAILABLE",
    "INVALID_INPUT",
    "ACCESS_DENIED",
    "RATE_LIMITED",
    "APPLICATION_ERROR",
    "DEPLOYMENT_FAILED",
    "DEPLOYMENT_UNKNOWN",
    "ROLLBACK_FAILED",
]


class Window(FrozenModel):
    environment: Environment
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start >= self.end:
            raise ValueError("开始时刻必须早于结束时刻")
        return self


class MetricsFilter(Window):
    service: Service | None = None
    model_version_id: UUID | None = None
    granularity: Literal["hour", "day", "week"] = "day"


class RequestScope(FrozenModel):
    org_id: UUID
    actor_id: UUID


class MetricsQuery(RequestScope):
    filters: MetricsFilter


class Quality(FrozenModel):
    model_version_id: UUID
    evaluation_report_id: UUID
    dataset_version_id: UUID
    cohort_ref: UUID
    normalization_version: BoundedText
    sample_count: PositiveCount
    errors: Count
    reference_characters: PositiveCount


class Latency(FrozenModel):
    method: Literal["per_request_nearest_rank"]
    sample_count: PositiveCount
    p95_ms: Measure


class ErrorCodeCount(FrozenModel):
    error_code: ErrorCode
    count: Count


class MetricBucket(FrozenModel):
    start: AwareDatetime
    end: AwareDatetime
    included_requests: Count | None = None
    successful_requests: Count | None = None
    excluded_cancelled: Count | None = None
    error_code_counts: Annotated[tuple[ErrorCodeCount, ...], Field(max_length=len(get_args(ErrorCode)))] | None = None
    latency: Latency | None = None
    quality: Quality | None = None

    @model_validator(mode="after")
    def coherent(self) -> Self:
        totals = self.included_requests
        successes = self.successful_requests
        if self.start >= self.end or (totals is None) != (successes is None):
            raise ValueError("指标窗口或成功率分母无效")
        if (
            totals is not None
            and successes is not None
            and (successes > totals or (self.latency is not None and self.latency.sample_count > totals))
        ):
            raise ValueError("请求统计超过有效样本")
        counts = self.error_code_counts
        if counts is not None:
            if totals is None or successes is None:
                raise ValueError("异常分类缺少纳入请求数或成功请求数")
            if len({item.error_code for item in counts}) != len(counts):
                raise ValueError("同一时间桶的错误码重复")
            if sum(item.count for item in counts) > totals - successes:
                raise ValueError("异常分类计数超过失败请求数")
        return self


class ResourceUsage(FrozenModel):
    resource: Literal["cpu", "gpu", "storage"]
    percent: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]
    sample_count: PositiveCount
    measured_at: AwareDatetime


class Overview(FrozenModel):
    online_model_count: Count | None = None
    deployment_instance_count: Count | None = None
    training_run_count: Count | None = None
    eligible_sample_count: Count | None = None
    request_count: Count | None = None


class MetricsReceipt(FrozenModel):
    query: MetricsQuery
    metrics: Annotated[tuple[MetricBucket, ...], Field(max_length=1000)]
    resource_usage: Annotated[tuple[ResourceUsage, ...], Field(max_length=100)]
    overview: Overview


class MetricsReply(FrozenModel):
    status: Status
    metrics: tuple[MetricBucket, ...] = ()
    resource_usage: tuple[ResourceUsage, ...] = ()
    overview: Overview | None = None


class LogFilter(Window):
    request_id: UUID | None = None
    service: Service | None = None
    status: LogStatus | None = None


class LogRow(FrozenModel):
    request_id: UUID
    trace_id: UUID | None = None
    service: Service
    environment: Environment
    status: LogStatus
    started_at: AwareDatetime
    latency_ms: Measure | None = None
    model_version_id: UUID | None = None
    error_code: ErrorCode | None = None


class LogsQuery(RequestScope):
    filters: LogFilter
    cursor: UUID | None = None
    limit: Annotated[StrictInt, Field(ge=1, le=10_000)] = 20


class LogsReceipt(FrozenModel):
    query: LogsQuery
    logs: Annotated[tuple[LogRow, ...], Field(max_length=10_000)]
    next_cursor: UUID | None


class LogsReply(FrozenModel):
    status: Status
    logs: tuple[LogRow, ...] = ()


class AlertObservation(FrozenModel):
    alert_id: UUID
    rule_version_id: UUID
    environment: Environment
    service: Service
    model_version_id: UUID | None = None
    operation_id: UUID | None = None
    severity: Literal["info", "warning", "critical"]
    state: Literal["pending", "firing", "resolved"]
    started_at: AwareDatetime
    observed_at: AwareDatetime
    resolved_at: AwareDatetime | None = None
    source_revision: Revision

    @model_validator(mode="after")
    def source_state(self) -> Self:
        if (
            self.observed_at < self.started_at
            or (self.state == "resolved") != (self.resolved_at is not None)
            or (self.resolved_at is not None and not self.started_at <= self.resolved_at <= self.observed_at)
        ):
            raise ValueError("告警状态与观测时间不一致")
        return self


class AlertQuery(RequestScope):
    environment: Environment


class AlertReceipt(FrozenModel):
    query: AlertQuery
    alerts: Annotated[tuple[AlertObservation, ...], Field(max_length=1000)]


class AlertView(FrozenModel):
    observation: AlertObservation
    state: AlertStatus
    owner_id: UUID | None
    acknowledged_at: AwareDatetime | None
    revision: Revision


class AlertList(FrozenModel):
    source_status: Status
    alerts: tuple[AlertView, ...]


class ChangeAlert(FrozenModel):
    alert_id: UUID
    owner_id: UUID
    action: Literal["ack", "transfer"]
    expected_revision: Revision
