import sqlite3
from dataclasses import replace
from hmac import compare_digest
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.report_authority.policy import Qualification
from shenban.product.reports.access import ReportScope
from shenban.product.reports.models import ReportVersion, SignReport
from shenban.product.reports.repository import ReviewEvidence, SignatureEvidence, VersionRecord, content_hash, seal_hash
from shenban.product.reports.source import ReportSource
from shenban.product.reports.workflow import ReportWorkflow, independent, state_error


class ReportSigning:
    def __init__(self, workflow: ReportWorkflow) -> None:
        self.workflow = workflow

    def sign(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        scope: ReportScope,
        original: ReportSource,
        record: VersionRecord,
        body: SignReport,
        event_id: UUID,
    ) -> tuple[VersionRecord, ReportScope]:
        report, approval = record.view, record.approval
        if report.status != "approved" or approval is None or report.reviewed_by is None:
            raise state_error(report, "当前报告须通过独立复核才可签发")
        if (
            report.revision != approval.approved_revision
            or report.snapshot_hash != approval.snapshot_hash
            or not compare_digest(body.snapshot_hash, approval.snapshot_hash)
            or not compare_digest(content_hash(report), approval.snapshot_hash)
            or secret_digest(original.completion.model_dump_json(by_alias=True)) != approval.assessment_evidence_hash
            or not independent(report, report.reviewed_by)
        ):
            raise state_error(report, "报告版本或复核内容已变化，请重新核对")
        self.workflow.require_scale(conn, scope, original, report)
        scope = self.workflow.permissions.read(
            conn, session, report.child_id, scope.org_id, report.org_id, report.report_version_id
        )
        self.workflow.permissions.require_editor(conn, scope)
        signer = self.workflow.authority.require(scope.identity, report.org_id, "sign", scope.now)
        self.require_current_review(conn, scope, report, approval, signer)
        signed = report.model_copy(
            update={
                "status": "signed",
                "revision": report.revision + 1,
                "updated_at": scope.now,
                "signed_at": scope.now,
                "signed_by": UUID(scope.identity.user_id),
                "notification_event_id": event_id,
            }
        )
        signature = SignatureEvidence(
            policy_ref=signer.policy_ref,
            policy_revision=signer.policy_revision,
            qualification_ref=signer.qualification_ref,
            signed_hash=seal_hash(signed),
        )
        return VersionRecord(signed, approval=approval, signature=signature), scope

    def require_current_review(
        self,
        conn: sqlite3.Connection,
        scope: ReportScope,
        report: ReportVersion,
        approval: ReviewEvidence,
        signer: Qualification,
    ) -> None:
        try:
            reviewer = self.workflow.access.identities.identity(conn, str(report.reviewed_by), now=scope.now)
            self.workflow.permissions.grants.for_identity(
                conn, reviewer, scope.resource, "report.read", "service", str(report.org_id), organization_only=True
            )
            self.workflow.permissions.require_editor(conn, replace(scope, identity=reviewer))
            live = self.workflow.authority.require(
                reviewer, report.org_id, "review", scope.now, approval=signer.approval
            )
        except ProductError as error:
            if error.status == 503:
                raise
            raise state_error(report, "原复核资格或授权已失效，请重新提交复核") from None
        recorded_policy = approval.policy_ref, approval.policy_revision
        if (
            recorded_policy != (live.policy_ref, live.policy_revision)
            or recorded_policy != (signer.policy_ref, signer.policy_revision)
            or live.qualification_ref != approval.qualification_ref
        ):
            raise state_error(report, "报告资格审批已变化，请重新提交复核")
