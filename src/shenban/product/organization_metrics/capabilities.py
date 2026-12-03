import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import fmean
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.models import CapabilityMetric, ScaleApproval
from shenban.product.assessment_scales.store import read_versions
from shenban.product.assessments.completion import capability_scores
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.organization_groups.store import organization_timezone
from shenban.product.organization_metrics.service import OrganizationMetricsService
from shenban.product.organization_metrics.therapist import therapist_children
from shenban.product.overview.models import MetricPeriod
from shenban.product.reports import repository, source
from shenban.product.reports.access import ReportAccess, ReportScope
from shenban.product.trends.windows import period_buckets

SIGNED_IN_WINDOW = """
SELECT v.*
FROM product_report_versions v
JOIN product_assessment_report_drafts d ON d.report_draft_id=v.report_id
JOIN product_assessment_completions c ON c.assessment_id=d.assessment_id
WHERE v.child_id=? AND v.org_id=? AND v.status='signed' AND v.updated_at<=?
AND c.completed_at>=? AND c.completed_at<?
AND v.version=(
    SELECT MAX(prior.version) FROM product_report_versions prior
    WHERE prior.report_id=v.report_id AND prior.status='signed' AND prior.updated_at<=?
)
"""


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


@dataclass(frozen=True)
class SeriesKey:
    metric: CapabilityMetric
    scale_version_id: UUID
    scale_version: int
    scale_title: str
    aggregation: Literal["mean", "sum"]


@dataclass(frozen=True)
class Observation:
    child_id: UUID
    report_version_id: UUID
    day: date
    value: float
    sample_count: int


def load_approval(conn: sqlite3.Connection, version: UUID, now: datetime) -> ScaleApproval | None:
    rows = read_versions(conn, "WHERE v.version_id=? AND v.origin='real'", (str(version),))
    if not rows:
        return None
    stored = rows[0]
    if stored.withdrawn_at is not None or stored.published_at > now.timestamp():
        return None
    approval = stored.approval()
    return approval if now < approval.expires_at else None


def project_report(
    record: repository.VersionRecord, original: source.ReportSource, approval: ScaleApproval, zone: ZoneInfo
) -> Iterator[tuple[SeriesKey, Observation]]:
    report, completed = record.view, original.completion
    if (
        record.approval is None
        or record.signature is None
        or report.status != "signed"
        or report.child_id != original.child_id
        or report.org_id != original.org_id
        or report.assessment_id != original.assessment_id
        or report.score_source != original.initial_version().score_source
        or record.approval.assessment_evidence_hash != secret_digest(completed.model_dump_json(by_alias=True))
        or approval.review_ref != completed.review_ref
        or approval.scale.snapshot != original.scale
        or completed.capability_scores != capability_scores(completed.answers, approval)
    ):
        raise sqlite3.IntegrityError("能力分项与量表审核、评估凭据或报告签发快照不一致")
    day = completed.completed_at.astimezone(zone).date()
    scale = approval.scale.snapshot
    for score in completed.capability_scores:
        yield (
            SeriesKey(score.metric, scale.scale_version_id, scale.version, scale.title, score.method),
            Observation(
                child_id=original.child_id,
                report_version_id=report.report_version_id,
                day=day,
                value=score.numerator / score.denominator,
                sample_count=score.sample_count,
            ),
        )


def points(
    observations: list[Observation], windows: tuple[MetricPeriod, ...], child_id: UUID | None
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
            series = self.series(conn, scopes, child_id, period, zone, now)
            self.access.identities.current_identity(conn, session, self.access.clock())
            return CapabilityTrends(org_id=org_id, child_id=child_id, period=period, series=series)

    def series(
        self,
        conn: sqlite3.Connection,
        scopes: list[ReportScope],
        child_id: UUID | None,
        period: MetricPeriod,
        zone: ZoneInfo,
        now: datetime,
    ) -> tuple[CapabilitySeries, ...]:
        first = datetime.combine(period.start, time.min, zone).timestamp()
        following = min(datetime.combine(period.end + timedelta(days=1), time.min, zone), now).timestamp()
        current = now.timestamp()
        approvals: dict[UUID, ScaleApproval | None] = {}
        grouped: dict[SeriesKey, list[Observation]] = {}
        for scope in scopes:
            if scope.resource.data_origin != "real":
                continue
            params = (str(scope.child_id), str(scope.org_id), current, first, following, current)
            for row in conn.execute(SIGNED_IN_WINDOW, params):
                record = repository.read_row(row)
                report = record.view
                try:
                    self.reports.read_identity(
                        conn, scope.identity, report.child_id, scope.org_id, report.org_id, report.report_version_id
                    )
                except ProductError as error:
                    if error.status not in (403, 404, 409):
                        raise
                    continue
                original = source.find(conn, report.report_id)
                if not original.completion.capability_scores:
                    continue
                version = original.scale.scale_version_id
                if version not in approvals:
                    approvals[version] = load_approval(conn, version, now)
                approval = approvals[version]
                if approval is not None:
                    for key, observation in project_report(record, original, approval, zone):
                        grouped.setdefault(key, []).append(observation)

        windows = tuple(period_buckets(period, "week"))
        return tuple(
            CapabilitySeries(
                metric=key.metric,
                scale_version_id=key.scale_version_id,
                scale_version=key.scale_version,
                scale_title=key.scale_title,
                aggregation=key.aggregation,
                points=points(observations, windows, child_id),
            )
            for key, observations in sorted(
                grouped.items(), key=lambda item: (item[0].metric, item[0].scale_title, item[0].scale_version)
            )
        )
