import sqlite3
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import FieldError, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.overview.access import OverviewAccess, OverviewScope
from shenban.product.overview.metrics import TrainingFacts, read_training_facts
from shenban.product.overview.models import ActivePlan, ChildOverview, Metric, MetricPeriod
from shenban.product.overview.reports import recent_signed_version_id
from shenban.product.plans.paging import PlanFilter, read_page
from shenban.product.reports.service import Reports
from shenban.product.training_tasks.store import read_day_instances


def window_error(field: str, message: str) -> ProductError:
    return ProductError(
        422, "VALIDATION_FAILED", message, (FieldError(field=field, code="INVALID_FIELD", message=message),)
    )


def select_period(
    start: date | None, end: date | None, timezone: str | None, family_timezone: str, today: date
) -> MetricPeriod:
    if timezone is not None and timezone != family_timezone:
        raise window_error("timezone", "统计时区须与儿童家庭时区一致")
    if start is None and end is None:
        return MetricPeriod(start=today - timedelta(days=6), end=today, timezone=family_timezone)
    if start is None or end is None:
        field = "start" if start is None else "end"
        raise window_error(field, "请选择统计起始和结束日期")
    if end < start:
        raise window_error("end", "结束日期不得早于起始日期")
    return MetricPeriod(start=start, end=end, timezone=family_timezone)


def overview_metrics(facts: TrainingFacts, period: MetricPeriod, now: datetime) -> tuple[Metric, ...]:
    return (
        Metric(
            key="trainingCompletionRate",
            value=100 * facts.completed / facts.scheduled if facts.scheduled else None,
            unit="percent",
            sample_count=facts.scheduled,
            period=period,
            calculation_version="training-completion-v1",
            updated_at=now,
            reason="NO_SCHEDULE" if not facts.scheduled else None,
            numerator=facts.completed,
            denominator=facts.scheduled,
        ),
        Metric(
            key="trainingDuration",
            value=facts.duration_ms,
            unit="ms",
            sample_count=facts.duration_samples,
            period=period,
            calculation_version="training-duration-v1",
            updated_at=now,
            reason="NO_DURATION_DATA" if facts.duration_ms is None else None,
        ),
        Metric(
            key="pronunciationClarity",
            value=None,
            unit="score",
            sample_count=0,
            period=period,
            calculation_version=None,
            updated_at=now,
            reason="ASSESSMENT_UNAVAILABLE",
        ),
        Metric(
            key="expressionAbility",
            value=None,
            unit="score",
            sample_count=0,
            period=period,
            calculation_version=None,
            updated_at=now,
            reason="ASSESSMENT_UNAVAILABLE",
        ),
    )


def active_plan(conn: sqlite3.Connection, child_id: UUID, scope: OverviewScope, today: date) -> ActivePlan | None:
    selection = PlanFilter(
        actor_id=scope.actor_id, child_id=child_id, org_id=scope.organization_id, status="active", as_of=today
    )
    plans, _ = read_page(conn, selection, None, 1)
    if not plans:
        return None
    plan = plans[0]
    return ActivePlan(plan_version_id=plan.plan_version_id, version=plan.version, goal=plan.goal)


class ChildOverviewService:
    def __init__(self, access: ProductAccess, reports: Reports) -> None:
        self.access = access
        self.authorization = OverviewAccess(access)
        self.reports = reports

    def read(
        self,
        session: ActiveSession,
        child_id: UUID,
        org_id: str | None,
        start: date | None,
        end: date | None,
        timezone: str | None,
    ) -> ChildOverview:
        now = self.access.clock()
        try:
            with connect(self.access.settings) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN")
                scope = self.authorization.authorize(conn, session, str(child_id), org_id, now)
                zone = ZoneInfo(scope.timezone)
                today = now.astimezone(zone).date()
                period = select_period(start, end, timezone, scope.timezone, today)
                facts = read_training_facts(conn, str(child_id), period.start, period.end, zone, now)
                plan = active_plan(conn, child_id, scope, today) if scope.can_read_plan else None
                tasks = read_day_instances(conn, str(child_id), today, today) if scope.can_read_plan else ()
            report_id = recent_signed_version_id(self.reports, session, child_id, scope.organization_id, period, now)
            return ChildOverview(
                child_id=child_id,
                period=period,
                today=today,
                metrics=overview_metrics(facts, period, now),
                active_plan=plan,
                today_tasks=tasks,
                recent_report_id=report_id,
                report_status="available" if report_id is not None else "unavailable",
                updated_at=now,
            )
        except (sqlite3.Error, OSError, ValueError, KeyError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "训练概览暂时无法核对，请重试", retryable=True) from None
