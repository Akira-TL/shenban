import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.assessment_scales.models import ScaleSnapshot
from shenban.product.assessments.completion import CompletionEvidence, ScoreSummary
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin
from shenban.product.overview.models import MetricPeriod
from shenban.product.reports.models import ReportMetric, ReportMetricKey, ReportPeriod, ReportScoreSource, ReportVersion

SOURCE = """
SELECT d.report_draft_id,d.created_at,c.data_origin,a.report_id,a.assessment_id,a.child_id,a.org_id,a.scale_version_id,
       a.scale_snapshot_json,a.assessment_type,e.evidence_json,f.timezone
FROM product_assessment_report_drafts d
JOIN product_assessments a ON a.assessment_id=d.assessment_id AND a.status='completed'
JOIN product_assessment_completions e ON e.assessment_id=a.assessment_id
JOIN product_children c ON c.child_id=a.child_id AND c.status='active'
JOIN product_families f ON f.family_id=c.owner_family_id
"""


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前范围可访问的评估报告")


def measurement(
    score: ScoreSummary, completed: CompletionEvidence, period: MetricPeriod, key: ReportMetricKey
) -> ReportMetric:
    overall = key == "assessmentScore"
    scale = completed.scale_version_id
    version = (
        f"assessment-score/v1/{scale}/{score.method}"
        if overall
        else f"assessment-capability-score/v1/{scale}/{key}/{score.method}"
    )
    return ReportMetric(
        key=key,
        value=score.numerator if score.denominator == 1 else score.numerator / score.denominator,
        sample_count=score.sample_count,
        period=period,
        calculation_version=version,
        updated_at=completed.completed_at,
        numerator=score.numerator,
        denominator=score.denominator,
        method=None if overall else score.method,
    )


def matches_source(report: ReportVersion, baseline: ReportVersion) -> bool:
    return (
        report.report_id == baseline.report_id
        and report.child_id == baseline.child_id
        and report.org_id == baseline.org_id
        and report.assessment_id == baseline.assessment_id
        and report.period == baseline.period
        and report.score_source == baseline.score_source
        and report.scores in (baseline.scores, baseline.scores[:1])
    )


@dataclass(frozen=True)
class ReportSource:
    report_id: UUID
    assessment_id: UUID
    child_id: UUID
    org_id: UUID
    timezone: str
    scale: ScaleSnapshot
    completion: CompletionEvidence
    created_at: datetime

    def initial_version(self) -> ReportVersion:
        score = self.completion.scores
        if score is None:
            raise missing()
        scale, completed = self.scale, self.completion
        day = completed.completed_at.astimezone(ZoneInfo(self.timezone)).date()
        metric_period = MetricPeriod(start=day, end=day, timezone=self.timezone)
        overall = measurement(score, completed, metric_period, "assessmentScore")
        capabilities = tuple(
            measurement(capability, completed, metric_period, capability.metric)
            for capability in completed.capability_scores
        )
        return ReportVersion(
            report_id=self.report_id,
            report_version_id=self.report_id,
            child_id=self.child_id,
            org_id=self.org_id,
            assessment_id=self.assessment_id,
            period=ReportPeriod(start=day, end=day, tz=self.timezone),
            version=1,
            revision=1,
            status="draft",
            updated_at=self.created_at,
            scores=(overall, *capabilities),
            score_source=ReportScoreSource(
                scale_id=scale.scale_id,
                scale_version_id=scale.scale_version_id,
                scale_title=scale.title,
                version=scale.version,
                review_ref=completed.review_ref,
                completed_at=completed.completed_at,
                method=score.method,
                numerator=score.numerator,
                denominator=score.denominator,
                sample_count=score.sample_count,
            ),
        )


def load(row: sqlite3.Row) -> ReportSource:
    completed = CompletionEvidence.model_validate_json(row["evidence_json"])
    scale = ScaleSnapshot.model_validate_json(row["scale_snapshot_json"])
    data_origin: DataOrigin = row["data_origin"]
    if data_origin != "real" or scale.kind != "professional" or completed.scores is None:
        raise missing()
    identifiers = (
        str(completed.assessment_id),
        str(completed.child_id),
        str(completed.org_id),
        str(completed.scale_version_id),
    )
    if (
        identifiers != (row["assessment_id"], row["child_id"], row["org_id"], row["scale_version_id"])
        or row["report_id"] != row["report_draft_id"]
        or completed.scale_version_id != scale.scale_version_id
        or scale.type != row["assessment_type"]
    ):
        raise sqlite3.IntegrityError("报告来源与评估完成凭据不一致")
    return ReportSource(
        UUID(row["report_draft_id"]),
        completed.assessment_id,
        completed.child_id,
        completed.org_id,
        row["timezone"],
        scale,
        completed,
        datetime.fromtimestamp(row["created_at"], UTC),
    )


def find(conn: sqlite3.Connection, report_id: UUID) -> ReportSource:
    row = conn.execute(SOURCE + " WHERE d.report_draft_id=?", (str(report_id),)).fetchone()
    if row is None:
        raise missing()
    return load(row)
