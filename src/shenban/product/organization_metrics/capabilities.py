import sqlite3
from datetime import date, datetime, timedelta
from statistics import fmean
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.models import CapabilityMetric
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.organization_groups.store import organization_timezone
from shenban.product.organization_metrics.service import OrganizationMetricsService
from shenban.product.organization_metrics.therapist import therapist_children
from shenban.product.overview.models import MetricPeriod
from shenban.product.reports.access import ReportAccess, ReportScope
from shenban.product.reports.capabilities import CapabilityEvidence, CapabilityGroup, CapabilityObservation
from shenban.product.trends.windows import period_buckets


class CapabilityPoint(ApiModel):
    start: date
    end: date
    value: float
    sample_count: int
    report_count: int
    child_count: int
    report_version_id: UUID | None


class CapabilitySeries(ApiModel):
    metric: CapabilityMetric
    scale_version_id: UUID
    scale_version: int
    scale_title: str
    aggregation: Literal["mean", "sum"]
    points: tuple[CapabilityPoint, ...]


class CapabilityTrends(ApiModel):
    org_id: UUID
    child_id: UUID | None
    period: MetricPeriod
    series: tuple[CapabilitySeries, ...]


def points(
    observations: list[CapabilityObservation], windows: tuple[MetricPeriod, ...], child_id: UUID | None
) -> tuple[CapabilityPoint, ...]:
    results: list[CapabilityPoint] = []
    for window in windows:
        actual = [item for item in observations if window.start <= item.day <= window.end]
        if not actual:
            continue
        results.append(
            CapabilityPoint(
                start=window.start,
                end=window.end,
                value=fmean(item.value for item in actual),
                sample_count=sum(item.sample_count for item in actual),
                report_count=len(actual),
                child_count=len({item.child_id for item in actual}),
                report_version_id=actual[0].report_version_id if child_id is not None and len(actual) == 1 else None,
            )
        )
    return tuple(results)


class TherapistCapabilityTrends:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.metrics = OrganizationMetricsService(access)
        self.reports = ReportAccess(access)

    def read(self, session: ActiveSession, org_id: UUID, child_id: UUID | None, days: int) -> CapabilityTrends:
        with self.metrics.transaction() as conn:
            conn.row_factory = sqlite3.Row
            children = therapist_children(self.metrics.directory, conn, session, org_id, child_id)
            scopes: list[ReportScope] = []
            for child in children:
                if "report.read" not in child.scopes:
                    continue
                try:
                    scopes.append(self.reports.read(conn, session, child.child_id, org_id))
                except ProductError as error:
                    if error.status not in (403, 404, 409):
                        raise
            if not scopes:
                raise ProductError(403, "GRANT_DENIED", "当前范围没有可读取的评估报告")
            now = self.access.clock()
            timezone = children[0].timezone if child_id is not None else organization_timezone(conn, str(org_id))
            zone = ZoneInfo(timezone)
            end = now.astimezone(zone).date()
            period = MetricPeriod(start=end - timedelta(days=days - 1), end=end, timezone=timezone)
            series = self.series(conn, scopes, child_id, period, now)
            self.access.identities.current_identity(conn, session, self.access.clock())
            return CapabilityTrends(org_id=org_id, child_id=child_id, period=period, series=series)

    def series(
        self,
        conn: sqlite3.Connection,
        scopes: list[ReportScope],
        child_id: UUID | None,
        period: MetricPeriod,
        now: datetime,
    ) -> tuple[CapabilitySeries, ...]:
        evidence = CapabilityEvidence(self.reports, conn, period, now)
        grouped: dict[CapabilityGroup, list[CapabilityObservation]] = {}
        for scope in scopes:
            if scope.resource.data_origin != "real":
                continue
            for group, observation in evidence.for_child(scope.identity, scope.child_id, scope.org_id):
                grouped.setdefault(group, []).append(observation)

        windows = tuple(period_buckets(period, "week"))
        return tuple(
            CapabilitySeries(
                metric=key.metric,
                scale_version_id=key.scale_version_id,
                scale_version=key.scale_version,
                scale_title=key.scale_title,
                aggregation=key.method,
                points=points(observations, windows, child_id),
            )
            for key, observations in sorted(
                grouped.items(), key=lambda item: (item[0].metric, item[0].scale_title, item[0].scale_version)
            )
        )
