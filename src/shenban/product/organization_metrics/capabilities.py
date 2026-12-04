import sqlite3
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.organization_groups.store import organization_timezone
from shenban.product.organization_metrics.aggregation import capability_series
from shenban.product.organization_metrics.models import CapabilitySeries
from shenban.product.organization_metrics.service import OrganizationMetricsService
from shenban.product.organization_metrics.therapist import therapist_children
from shenban.product.overview.models import MetricPeriod
from shenban.product.reports.access import ReportAccess, ReportScope
from shenban.product.reports.capabilities import CapabilityEvidence
from shenban.product.trends.windows import period_buckets


class CapabilityTrends(ApiModel):
    org_id: UUID
    child_id: UUID | None
    period: MetricPeriod
    series: tuple[CapabilitySeries, ...]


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
        windows = tuple(period_buckets(period, "week"))
        observations = (
            observation
            for scope in scopes
            if scope.resource.data_origin == "real"
            for observation in evidence.for_child(scope.identity, scope.child_id, scope.org_id)
        )
        return capability_series(observations, windows, child_id=child_id)
