import sqlite3
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.overview.access import OverviewAccess
from shenban.product.overview.metrics import read_training_facts
from shenban.product.overview.models import Metric, MetricKey, MetricPeriod
from shenban.product.overview.service import overview_metrics, select_period
from shenban.product.trends.comparison import compare_metric
from shenban.product.trends.models import ChildTrends, Granularity
from shenban.product.trends.windows import period_buckets, previous_period

DEFAULT_KEYS: tuple[MetricKey, ...] = (
    "trainingCompletionRate",
    "trainingDuration",
    "pronunciationClarity",
    "expressionAbility",
)


def read_metrics(
    connection: sqlite3.Connection, child_id: str, period: MetricPeriod, zone: ZoneInfo, now: datetime
) -> dict[MetricKey, Metric]:
    facts = read_training_facts(connection, child_id, period.start, period.end, zone, now)
    return {metric.key: metric for metric in overview_metrics(facts, period, now)}


def trend_values(
    connection: sqlite3.Connection,
    child: UUID,
    period: MetricPeriod,
    granularity: Granularity,
    keys: tuple[MetricKey, ...],
    zone: ZoneInfo,
    now: datetime,
) -> ChildTrends:
    child_id = str(child)
    today = now.astimezone(zone).date()
    windows = tuple(period_buckets(period, granularity))
    metrics = read_metrics(connection, child_id, period, zone, now)
    preceding = previous_period(period)
    baseline = read_metrics(connection, child_id, preceding, zone, now) if preceding is not None else {}
    plotted = tuple(key for key in keys if metrics[key].value is not None)
    series: list[Metric] = []
    if plotted:
        for window in windows:
            row = metrics if window == period else read_metrics(connection, child_id, window, zone, now)
            series.extend(row[key] for key in plotted)
    return ChildTrends(
        child_id=child,
        today=today,
        period=period,
        granularity=granularity,
        series=tuple(series),
        comparison=tuple(compare_metric(metrics[key], baseline.get(key), today) for key in keys),
        updated_at=now,
    )


class ChildTrendsService:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.authorization = OverviewAccess(access)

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
                return trend_values(conn, child_id, period, granularity, keys or DEFAULT_KEYS, zone, now)
        except (sqlite3.Error, OSError, ValueError, KeyError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "成长趋势暂时无法核对，请重试", retryable=True) from None
