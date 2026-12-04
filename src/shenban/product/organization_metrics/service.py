import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shenban.product.access import ProductAccess
from shenban.product.children.staff import AuthorizedTrainingChild, StaffChildDirectory
from shenban.product.collaboration_tasks.service import count_open_collaborations
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin
from shenban.product.identity.models import ActiveSession, IdentityView, MembershipView
from shenban.product.organization_groups.store import organization_timezone
from shenban.product.organization_metrics.aggregation import capability_series
from shenban.product.organization_metrics.models import CapabilitySeries, OrganizationMetricBucket, OrganizationMetrics
from shenban.product.overview.access import OverviewScope
from shenban.product.overview.metrics import TrainingFacts, read_training_facts
from shenban.product.overview.models import MetricPeriod
from shenban.product.overview.service import active_plan, overview_metrics, window_error
from shenban.product.recovery.ledger import RecoveryError, attach, binding, require_current
from shenban.product.reports.access import ReportAccess
from shenban.product.reports.capabilities import CapabilityEvidence
from shenban.product.trends.models import Granularity
from shenban.product.trends.windows import period_buckets


@dataclass(frozen=True)
class MetricsScope:
    org_id: UUID
    group_id: UUID | None
    member: MembershipView
    children: tuple[AuthorizedTrainingChild, ...]
    zone: ZoneInfo
    origin: DataOrigin
    identity: IdentityView
    report_children: tuple[UUID, ...]


def cohort_facts(
    connection: sqlite3.Connection,
    children: tuple[AuthorizedTrainingChild, ...],
    period: MetricPeriod,
    zone: ZoneInfo,
    now: datetime,
) -> tuple[TrainingFacts, int]:
    child_facts = tuple(
        read_training_facts(
            connection,
            str(child.child_id),
            period.start,
            period.end,
            ZoneInfo(child.timezone),
            now,
            reporting_timezone=zone,
        )
        for child in children
    )
    durations = [item.duration_ms for item in child_facts if item.duration_ms is not None]
    summary = TrainingFacts(
        completed=sum(item.completed for item in child_facts),
        scheduled=sum(item.scheduled for item in child_facts),
        duration_ms=sum(durations) if durations else None,
        duration_samples=sum(item.duration_samples for item in child_facts),
    )
    return summary, sum(item.scheduled > 0 for item in child_facts)


def visible_plans(
    connection: sqlite3.Connection, member: MembershipView, children: tuple[AuthorizedTrainingChild, ...], now: datetime
) -> int | None:
    if "plan.read" not in member.actions and "plan.write" not in member.actions:
        return None
    return sum(
        active_plan(
            connection,
            child.child_id,
            OverviewScope(member.user_id, member.org_id, child.timezone, True),
            now.astimezone(ZoneInfo(child.timezone)).date(),
        )
        is not None
        for child in children
        if "plan.read" in child.scopes or "plan.write" in child.scopes
    )


class OrganizationMetricsService:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.directory = StaffChildDirectory(access)
        self.reports = ReportAccess(access)

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        settings = self.access.settings
        try:
            with connect(settings) as connection:
                connection.row_factory = sqlite3.Row
                if settings.erasure_ledger_path is not None:
                    attach(connection, settings)
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                if settings.erasure_ledger_path is not None:
                    require_current(connection)
                elif binding(connection) is not None:
                    raise RecoveryError("须配置独立的删除清单")
                yield connection
        except (sqlite3.Error, OSError, ValueError, ZoneInfoNotFoundError, RecoveryError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "机构统计暂时无法核对，请重试", retryable=True) from None
        except OverflowError:
            raise window_error("start", "统计起止日期超出当前时区可计算的范围") from None

    def scope(
        self, connection: sqlite3.Connection, session: ActiveSession, org_id: UUID, group_id: UUID | None
    ) -> MetricsScope:
        member, authorized = self.directory.authorized_children(
            connection,
            session,
            str(org_id),
            group_id=group_id,
            requested=("progress.read", "plan.read", "plan.write", "report.read"),
        )
        identity = self.access.identities.current_identity(connection, session, self.access.clock())
        origin: DataOrigin = "synthetic" if identity.identity_provider == "local_research" else "real"
        zone = ZoneInfo(organization_timezone(connection, str(org_id)))
        children = []
        report_children = []
        for child in authorized:
            training_scopes = tuple(action for action in child.scopes if action != "report.read")
            if training_scopes:
                children.append(replace(child, scopes=training_scopes))
            if "report.read" in child.scopes:
                report_children.append(child.child_id)
        return MetricsScope(org_id, group_id, member, tuple(children), zone, origin, identity, tuple(report_children))

    def project(
        self,
        connection: sqlite3.Connection,
        scope: MetricsScope,
        start: date,
        end: date,
        granularity: Granularity,
        now: datetime,
        *,
        include_capabilities: bool = True,
    ) -> OrganizationMetrics:
        if start > end:
            raise window_error("end", "结束日期不得早于起始日期")
        period = MetricPeriod(start=start, end=end, timezone=scope.zone.key)
        windows = tuple(period_buckets(period, granularity))
        trainees = tuple(child for child in scope.children if "progress.read" in child.scopes)
        facts, in_training = cohort_facts(connection, trainees, period, scope.zone, now)
        series = []
        for window in windows:
            bucket = facts if window == period else cohort_facts(connection, trainees, window, scope.zone, now)[0]
            series.append(OrganizationMetricBucket(period=window, metrics=overview_metrics(bucket, window, now)))
        plans = visible_plans(connection, scope.member, scope.children, now)
        capabilities: tuple[CapabilitySeries, ...] = ()
        if include_capabilities and scope.origin == "real" and scope.report_children:
            evidence = CapabilityEvidence(self.reports, connection, period, now, eligibility_at=self.access.clock())
            observations = (
                observation
                for child_id in scope.report_children
                for observation in evidence.for_child(scope.identity, child_id, scope.org_id)
            )
            capabilities = capability_series(observations, windows, include_summary=True)
        return OrganizationMetrics(
            org_id=scope.org_id,
            group_id=scope.group_id,
            period=period,
            granularity=granularity,
            authorized_child_count=len(trainees),
            in_training_child_count=in_training,
            active_plan_count=plans,
            metrics=overview_metrics(facts, period, now),
            series=tuple(series),
            capability_series=capabilities,
        )

    def read(
        self,
        session: ActiveSession,
        org_id: UUID,
        group_id: UUID | None,
        start: date,
        end: date,
        granularity: Granularity,
        *,
        child_id: UUID | None = None,
    ) -> OrganizationMetrics:
        with self.transaction() as connection:
            scope = self.scope(connection, session, org_id, group_id)
            if child_id is not None:
                children = tuple(
                    row for row in scope.children if row.child_id == child_id and "progress.read" in row.scopes
                )
                if not children:
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前班组内可读取的儿童训练进度")
                report_children = tuple(item for item in scope.report_children if item == child_id)
                scope = replace(scope, children=children, report_children=report_children)
            result = self.project(connection, scope, start, end, granularity, self.access.clock())
            open_items = (
                count_open_collaborations(connection, self.access, session, org_id, group_id)
                if child_id is None
                else None
            )
            self.access.identities.current_identity(connection, session, self.access.clock())
            return result.model_copy(update={"child_id": child_id, "open_collaboration_count": open_items})
