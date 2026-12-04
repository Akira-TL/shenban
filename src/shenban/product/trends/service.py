import sqlite3
from collections.abc import Iterable
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.overview.access import OverviewAccess
from shenban.product.overview.metrics import read_training_facts
from shenban.product.overview.models import MetricKey, MetricPeriod
from shenban.product.overview.service import overview_metrics, select_period
from shenban.product.reports.access import ReportAccess
from shenban.product.reports.capabilities import CapabilityEvidence, CapabilityGroup, CapabilityObservation
from shenban.product.trends.capabilities import ASSESSMENT_KEYS, assessment_series
from shenban.product.trends.comparison import compare_metric
from shenban.product.trends.models import ChildTrends, Granularity, MetricComparison, TrendMetric
from shenban.product.trends.windows import period_buckets, previous_period

DEFAULT_KEYS: tuple[MetricKey, ...] = (
    "trainingCompletionRate",
    "trainingDuration",
    "pronunciationClarity",
    "expressionAbility",
)


def read_metrics(
    connection: sqlite3.Connection, child_id: str, period: MetricPeriod, zone: ZoneInfo, now: datetime
) -> dict[MetricKey, TrendMetric]:
    facts = read_training_facts(connection, child_id, period.start, period.end, zone, now)
    return {
        metric.key: TrendMetric.model_validate(metric, from_attributes=True)
        for metric in overview_metrics(facts, period, now)
    }


def trend_values(
    connection: sqlite3.Connection,
    child: UUID,
    period: MetricPeriod,
    granularity: Granularity,
    keys: tuple[MetricKey, ...],
    zone: ZoneInfo,
    now: datetime,
    evidence: Iterable[tuple[CapabilityGroup, CapabilityObservation]] = (),
) -> ChildTrends:
    child_id = str(child)
    today = now.astimezone(zone).date()
    windows = tuple(period_buckets(period, granularity))
    metrics = read_metrics(connection, child_id, period, zone, now)
    preceding = previous_period(period)
    baseline = read_metrics(connection, child_id, preceding, zone, now) if preceding is not None else {}
    plotted = tuple(key for key in keys if metrics[key].value is not None)
    series: list[TrendMetric] = []
    if plotted:
        for window in windows:
            row = metrics if window == period else read_metrics(connection, child_id, window, zone, now)
            series.extend(row[key] for key in plotted)
    assessments = assessment_series(evidence, period, preceding, windows, keys, now)
    comparison: list[MetricComparison] = []
    for key in keys:
        if key in assessments:
            for item in assessments[key]:
                series.extend(item.points)
                comparison.append(item.comparison)
        else:
            comparison.append(compare_metric(metrics[key], baseline.get(key), today))
    return ChildTrends(
        child_id=child,
        today=today,
        period=period,
        granularity=granularity,
        series=tuple(series),
        comparison=tuple(comparison),
        updated_at=now,
    )


class ChildTrendsService:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.authorization = OverviewAccess(access)
        self.reports = ReportAccess(access)

    def read(
        self,
        session: ActiveSession,
        child_id: UUID,
        org_id: str | None,
        *,
        start: date | None,
        end: date | None,
        granularity: Granularity,
        keys: tuple[MetricKey, ...],
    ) -> ChildTrends:
        now = self.access.clock()
        try:
            with connect(self.access.settings) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN")
                scope = self.authorization.authorize(conn, session, str(child_id), org_id, now, include_plan=False)
                zone = ZoneInfo(scope.timezone)
                today = now.astimezone(zone).date()
                period = select_period(start, end, None, scope.timezone, today)
                wanted = keys or DEFAULT_KEYS
                evidence: Iterable[tuple[CapabilityGroup, CapabilityObservation]] = ()
                if ASSESSMENT_KEYS.intersection(wanted):
                    preceding = previous_period(period)
                    combined = period.model_copy(update={"start": preceding.start}) if preceding else period
                    identity = self.access.identities.current_identity(conn, session, now)
                    organization = UUID(scope.organization_id) if scope.organization_id is not None else None
                    evidence = CapabilityEvidence(self.reports, conn, combined, now).for_child(
                        identity, child_id, organization
                    )
                return trend_values(conn, child_id, period, granularity, wanted, zone, now, evidence)
        except (sqlite3.Error, OSError, ValueError, KeyError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "成长趋势暂时无法核对，请重试", retryable=True) from None
