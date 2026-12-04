import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.assessment_scales.models import CapabilityMetric, ScaleApproval
from shenban.product.assessment_scales.store import read_versions
from shenban.product.assessments.completion import capability_scores
from shenban.product.errors import ProductError
from shenban.product.identity.models import IdentityView
from shenban.product.identity.store import secret_digest
from shenban.product.overview.models import MetricPeriod
from shenban.product.reports import repository, source
from shenban.product.reports.access import ReportAccess

SIGNED_IN_WINDOW = """
SELECT v.*
FROM product_report_versions v
JOIN product_children child ON child.child_id=v.child_id AND child.status='active' AND child.data_origin='real'
JOIN product_assessment_report_drafts d ON d.report_draft_id=v.report_id
JOIN product_assessment_completions c ON c.assessment_id=d.assessment_id
WHERE v.child_id=? AND v.status='signed' AND v.updated_at<=?
AND c.completed_at>=? AND c.completed_at<=? AND (? IS NULL OR c.completed_at<?)
AND v.version=(
    SELECT MAX(prior.version) FROM product_report_versions prior
    WHERE prior.report_id=v.report_id AND prior.status='signed' AND prior.updated_at<=?
)
"""


@dataclass(frozen=True)
class CapabilityGroup:
    metric: CapabilityMetric
    scale_version_id: UUID
    scale_version: int
    scale_title: str
    method: Literal["mean", "sum"]


@dataclass(frozen=True)
class CapabilityObservation:
    child_id: UUID
    report_version_id: UUID
    day: date
    value: float
    sample_count: int


def confirmed_approval(
    conn: sqlite3.Connection, version: UUID, now: datetime, *, eligibility_at: datetime | None = None
) -> ScaleApproval | None:
    rows = read_versions(conn, "WHERE v.version_id=? AND v.origin='real'", (str(version),))
    if not rows:
        return None
    stored = rows[0]
    if stored.withdrawn_at is not None or stored.published_at > now.timestamp():
        return None
    approval = stored.approval()
    return approval if max(now, eligibility_at or now) < approval.expires_at else None


def project_report(
    record: repository.VersionRecord, original: source.ReportSource, approval: ScaleApproval, zone: ZoneInfo
) -> Iterator[tuple[CapabilityGroup, CapabilityObservation]]:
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
            CapabilityGroup(score.metric, scale.scale_version_id, scale.version, scale.title, score.method),
            CapabilityObservation(
                child_id=original.child_id,
                report_version_id=report.report_version_id,
                day=day,
                value=score.numerator / score.denominator,
                sample_count=score.sample_count,
            ),
        )


class CapabilityEvidence:
    def __init__(
        self,
        reports: ReportAccess,
        conn: sqlite3.Connection,
        period: MetricPeriod,
        now: datetime,
        *,
        eligibility_at: datetime | None = None,
    ) -> None:
        self.reports = reports
        self.conn = conn
        self.now = now
        self.eligibility_at = eligibility_at
        self.zone = ZoneInfo(period.timezone)
        self.first = datetime.combine(period.start, time.min, self.zone).timestamp()
        self.following = (
            datetime.combine(period.end + timedelta(days=1), time.min, self.zone).timestamp()
            if period.end < now.astimezone(self.zone).date()
            else None
        )
        self.approvals: dict[UUID, ScaleApproval | None] = {}

    def for_child(
        self, identity: IdentityView, child: UUID, organization: UUID | None
    ) -> Iterator[tuple[CapabilityGroup, CapabilityObservation]]:
        as_of = self.now.timestamp()
        if as_of < self.first:
            return
        params = (str(child), as_of, self.first, as_of, self.following, self.following, as_of)
        sql = SIGNED_IN_WINDOW
        if organization is not None:
            sql += " AND v.org_id=?"
            rows = self.conn.execute(sql, (*params, str(organization)))
        else:
            rows = self.conn.execute(sql, params)
        for row in rows:
            try:
                self.reports.read_identity(
                    self.conn, identity, child, organization, UUID(row["org_id"]), UUID(row["report_version_id"])
                )
            except ProductError as error:
                if error.status not in (403, 404, 409):
                    raise
                continue
            record = repository.read_row(row)
            original = source.find(self.conn, record.view.report_id)
            if not original.completion.capability_scores:
                continue
            version = original.scale.scale_version_id
            if version not in self.approvals:
                self.approvals[version] = confirmed_approval(
                    self.conn, version, self.now, eligibility_at=self.eligibility_at
                )
            approval = self.approvals[version]
            if approval is not None:
                yield from project_report(record, original, approval, self.zone)
