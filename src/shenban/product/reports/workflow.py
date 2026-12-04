import sqlite3
from dataclasses import replace
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.catalog import AssessmentScales
from shenban.product.assessments.authority import AssessmentAuthority, TherapistScope
from shenban.product.assessments.completion import capability_scores
from shenban.product.errors import ProductError
from shenban.product.identity.store import secret_digest
from shenban.product.report_authority.policy import ReportAuthority
from shenban.product.reports.access import ReportAccess, ReportScope
from shenban.product.reports.models import ReportAction, ReportVersion, ReviewReport
from shenban.product.reports.repository import ReviewEvidence, VersionRecord, content_hash
from shenban.product.reports.source import ReportSource, matches_source


def state_error(view: ReportVersion, message: str) -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", message, current_revision=view.revision)


def can_submit(view: ReportVersion, actor_id: UUID) -> bool:
    return view.status in ("draft", "approved") and view.author_id == actor_id and view.conclusion is not None


def independent(view: ReportVersion, actor_id: UUID) -> bool:
    return (
        view.author_id is not None
        and view.submitted_by is not None
        and actor_id
        not in (
            view.author_id,
            view.submitted_by,
        )
    )


class ReportWorkflow:
    def __init__(self, access: ProductAccess, permissions: ReportAccess) -> None:
        self.access = access
        self.permissions = permissions
        self.assessment = AssessmentAuthority(access)
        self.scales = AssessmentScales(access.settings)
        self.authority = ReportAuthority(access.settings)

    def actions(self, scope: ReportScope, view: ReportVersion) -> tuple[ReportAction, ...]:
        org_id = scope.org_id
        if org_id is None:
            return ()
        actor_id = UUID(scope.identity.user_id)
        actions: tuple[ReportAction, ...] = ("edit",)
        if can_submit(view, actor_id):
            actions += ("submit",)
        if (
            view.status == "in_review"
            and independent(view, actor_id)
            and self.authority.available(scope.identity, org_id, "review", scope.now)
        ):
            actions += ("approve", "return")
        if view.status == "approved" and self.authority.available(scope.identity, org_id, "sign", scope.now):
            actions += ("sign",)
        return actions

    def require_scale(
        self, conn: sqlite3.Connection, scope: ReportScope, original: ReportSource, report: ReportVersion
    ) -> None:
        member = TherapistScope(scope.identity, original.org_id, scope.now)
        child = self.assessment.child(conn, member, original.child_id, original.assessment_id)
        current = self.scales.approved(
            conn,
            original.scale.scale_version_id,
            assessment_type=original.scale.type,
            origin=child.origin,
            age_years=child.age_years,
            now=scope.now,
        )
        if current.scale.snapshot != original.scale or current.review_ref != original.completion.review_ref:
            raise state_error(report, "报告引用的量表和审核依据已变化，请核对原评估")
        completed = original.completion
        if completed.capability_scores and completed.capability_scores != capability_scores(completed.answers, current):
            raise state_error(report, "能力分项和获准量表的计分依据不一致")
        baseline = replace(original, timezone=report.period.tz).initial_version()
        if not matches_source(report, baseline):
            raise state_error(report, "报告分数和评估完成凭据无法一致核对")

    def review(
        self,
        conn: sqlite3.Connection,
        scope: ReportScope,
        original: ReportSource,
        report: ReportVersion,
        body: ReviewReport,
    ) -> VersionRecord:
        actor_id = UUID(scope.identity.user_id)
        if body.action == "submit":
            if not can_submit(report, actor_id):
                raise state_error(report, "请由结论作者保存有效草稿后提交复核")
            return VersionRecord(
                report.model_copy(
                    update={
                        "status": "in_review",
                        "revision": report.revision + 1,
                        "updated_at": scope.now,
                        "submitted_by": actor_id,
                        "reviewed_by": None,
                        "reviewed_at": None,
                        "return_reason": None,
                        "snapshot_hash": None,
                    }
                )
            )
        if report.status != "in_review":
            raise state_error(report, "请先提交本版本，再进行复核")
        if not independent(report, actor_id):
            raise ProductError(403, "GRANT_DENIED", "报告作者和提交人不能复核本版本")
        permit = self.authority.require(scope.identity, original.org_id, "review", scope.now)
        if body.action == "return":
            return VersionRecord(
                report.model_copy(
                    update={
                        "status": "returned",
                        "revision": report.revision + 1,
                        "updated_at": scope.now,
                        "reviewed_by": actor_id,
                        "reviewed_at": scope.now,
                        "return_reason": body.reason,
                    }
                )
            )
        self.require_scale(conn, scope, original, report)
        snapshot_hash = content_hash(report)
        approved = report.model_copy(
            update={
                "status": "approved",
                "revision": report.revision + 1,
                "updated_at": scope.now,
                "reviewed_by": actor_id,
                "reviewed_at": scope.now,
                "snapshot_hash": snapshot_hash,
            }
        )
        proof = ReviewEvidence(
            policy_ref=permit.policy_ref,
            policy_revision=permit.policy_revision,
            qualification_ref=permit.qualification_ref,
            approved_revision=approved.revision,
            snapshot_hash=snapshot_hash,
            assessment_evidence_hash=secret_digest(original.completion.model_dump_json(by_alias=True)),
        )
        return VersionRecord(approved, approval=proof)
