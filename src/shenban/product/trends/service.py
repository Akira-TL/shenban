import sqlite3
from collections.abc import Iterable
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.identity.models import ActiveSession
from shenban.product.overview.access import OverviewAccess
from shenban.product.overview.metrics import read_training_facts
from shenban.product.overview.models import ASSESSMENT_KEYS, MetricKey, MetricPeriod
from shenban.product.overview.service import overview_metrics, select_period, unavailable_assessments, window_error
from shenban.product.reports.capabilities import CapabilityEvidence, CapabilityGroup, CapabilityObservation
from shenban.product.reports.service import Reports
from shenban.product.trends.capabilities import assessment_series
from shenban.product.trends.comparison import compare_metric
from shenban.product.trends.models import ChildTrends, Granularity, MetricComparison, TrendMetric
from shenban.product.trends.windows import period_buckets, previous_period

DEFAULT_KEYS: tuple[MetricKey, ...] = (
    "trainingCompletionRate",
    "trainingDuration",
    *ASSESSMENT_KEYS,
)


def read_metrics(
    connection: sqlite3.Connection,
    child_id: str,
    period: MetricPeriod,
    keys: tuple[MetricKey, ...],
    zone: ZoneInfo,
    now: datetime,
) -> dict[MetricKey, TrendMetric]:
    if all(key in ASSESSMENT_KEYS for key in keys):
        metrics = unavailable_assessments(period, now)
    else:
        facts = read_training_facts(connection, child_id, period.start, period.end, zone, now)
        metrics = overview_metrics(facts, period, now)
    return {
        metric.key: TrendMetric.model_validate(metric, from_attributes=True) for metric in metrics if metric.key in keys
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
    *,
    report_version_id: UUID | None = None,
) -> ChildTrends:
    child_id = str(child)
    today = now.astimezone(zone).date()
    windows = tuple(period_buckets(period, granularity))
    metrics = read_metrics(connection, child_id, period, keys, zone, now)
    preceding = previous_period(period)
    baseline = read_metrics(connection, child_id, preceding, keys, zone, now) if preceding is not None else {}
    plotted = tuple(key for key in keys if metrics[key].value is not None)
    series: list[TrendMetric] = []
    if plotted:
        for window in windows:
            row = metrics if window == period else read_metrics(connection, child_id, window, plotted, zone, now)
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
        report_version_id=report_version_id,
    )


class ChildTrendsService:
    def __init__(self, access: ProductAccess, reports: Reports) -> None:
        self.access = access
        self.authorization = OverviewAccess(access)
        self.reports = reports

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
        report_version_id: UUID | None = None,
    ) -> ChildTrends:
        now = self.access.clock()
        organization = UUID(org_id) if org_id is not None else None
        with self.reports.transaction() as conn:
            through: date | None = None
            if report_version_id is None:
                scope = self.authorization.authorize(conn, session, str(child_id), org_id, now, include_plan=False)
                timezone = scope.timezone
                wanted = keys or DEFAULT_KEYS
            else:
                if organization is None:
                    raise window_error("orgId", "从报告读取能力趋势须指定报告所在机构")
                if any(key not in ASSESSMENT_KEYS for key in keys):
                    raise window_error("metricKeys", "从报告只能查询获授权的评估能力指标")
                report = self.reports.version_in(conn, session, organization, report_version_id, child_id=child_id)
                timezone = report.period.tz
                through = report.period.end
                if end is not None and end > through:
                    raise window_error("end", "结束日期不得晚于所选报告的评估日期")
                wanted = keys or ASSESSMENT_KEYS

            zone = ZoneInfo(timezone)
            today = now.astimezone(zone).date()
            period = select_period(start, end, None, timezone, min(through, today) if through else today)
            evidence: Iterable[tuple[CapabilityGroup, CapabilityObservation]] = ()
            if any(key in ASSESSMENT_KEYS for key in wanted):
                preceding = previous_period(period)
                combined = period.model_copy(update={"start": preceding.start}) if preceding else period
                identity = self.access.identities.current_identity(conn, session, now)
                evidence = CapabilityEvidence(self.reports.permissions, conn, combined, now).for_child(
                    identity, child_id, organization
                )
            return trend_values(
                conn, child_id, period, granularity, wanted, zone, now, evidence, report_version_id=report_version_id
            )
