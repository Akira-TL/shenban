import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.expression_exports.authority import expired
from shenban.product.grants.access import GrantAccess
from shenban.product.grants.models import GrantRecord
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.report_exports import pdf
from shenban.product.report_exports.models import (
    ReportExportBinding,
    ReportExportLayout,
    ReportExportOptions,
    ReportFormat,
)
from shenban.product.report_exports.policy import OrganizationExportApproval, ReportExportPolicy
from shenban.product.report_exports.repository import ReportExportJob
from shenban.product.reports import repository
from shenban.product.reports.access import ReportAccess, ReportScope
from shenban.product.reports.models import Digest, ReportVersion


@dataclass(frozen=True)
class ReportExportTarget:
    report: ReportVersion
    signed_hash: Digest
    scope: ReportScope


def signed_version(
    conn: sqlite3.Connection, report_version_id: UUID, child_id: UUID | None = None
) -> tuple[ReportVersion, Digest]:
    record = repository.find(conn, report_version_id)
    if (
        record is None
        or record.signature is None
        or record.view.status != "signed"
        or (child_id is not None and record.view.child_id != child_id)
    ):
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前范围可导出的签发报告。")
    return record.view, record.signature.signed_hash


def timestamps(conn: sqlite3.Connection, scope: ReportScope) -> tuple[datetime, ...]:
    reader = scope.permit
    deadlines: list[datetime] = []
    for consent in reader.consent_bindings:
        row = conn.execute(
            "SELECT expires_at FROM product_consents WHERE consent_id=? AND child_id=? AND revoked_at IS NULL",
            (consent.consent_id, reader.child_id),
        ).fetchone()
        if row is None:
            raise GrantAccess.denied()
        if row[0] is not None:
            deadlines.append(datetime.fromtimestamp(row[0], UTC))
    if reader.membership_id is not None:
        member = next((item for item in scope.identity.memberships if item.membership_id == reader.membership_id), None)
        if member is None or member.revision != reader.membership_revision:
            raise GrantAccess.denied()
        deadlines.append(member.expires_at)
    if reader.grant_id is not None:
        row = conn.execute(
            "SELECT record_json FROM product_grants WHERE grant_id=? AND child_id=? AND grant_version=?",
            (reader.grant_id, reader.child_id, reader.grant_version),
        ).fetchone()
        if row is None:
            raise GrantAccess.denied()
        grant = GrantRecord.model_validate_json(row[0])
        if grant.authorization is None:
            raise GrantAccess.denied()
        deadlines.append(grant.authorization.expires_at)
    return tuple(deadlines)


def deadline(
    conn: sqlite3.Connection, target: ReportExportTarget, policy: OrganizationExportApproval, created_at: datetime
) -> datetime:
    authorized_to = min((policy.expires_at, *timestamps(conn, target.scope)))
    remaining = (authorized_to - created_at).total_seconds()
    return created_at + timedelta(seconds=min(remaining, policy.ttl_seconds))


class ReportExportAccess:
    def __init__(self, access: ProductAccess, reports: ReportAccess) -> None:
        self.access, self.reports = access, reports
        self.policy = ReportExportPolicy(access.settings)

    def eligible(self, scope: ReportScope) -> None:
        if scope.org_id is None:
            return
        membership = next((item for item in scope.identity.memberships if item.org_id == str(scope.org_id)), None)
        if membership is None or membership.role is not Role.THERAPIST:
            raise self.reports.grants.denied()

    def use_version(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        version_id: UUID,
        org_id: UUID | None,
        child_id: UUID | None = None,
    ) -> ReportExportTarget:
        report, signed_hash = signed_version(conn, version_id, child_id)
        scope = self.reports.read(conn, session, report.child_id, org_id, report.org_id, version_id)
        self.eligible(scope)
        return ReportExportTarget(report, signed_hash, scope)

    def formats(self, policy: OrganizationExportApproval) -> tuple[ReportFormat, ...]:
        if policy.pdf is not None and pdf.pdf_available(policy.pdf.font_path):
            return ("json", "pdf")
        return ("json",)

    def options(self, target: ReportExportTarget) -> ReportExportOptions:
        try:
            policy = self.policy.require(target.report.org_id, target.scope.now)
        except ProductError as error:
            if error.code != "EXPORT_POLICY_UNAVAILABLE":
                raise
            return ReportExportOptions(
                child_id=target.report.child_id,
                report_version_id=target.report.report_version_id,
                formats=(),
                error_code="EXPORT_POLICY_UNAVAILABLE",
            )
        return ReportExportOptions(
            child_id=target.report.child_id,
            report_version_id=target.report.report_version_id,
            formats=self.formats(policy),
        )

    def require_policy(
        self, target: ReportExportTarget, format: ReportFormat, *, generate: bool = False
    ) -> OrganizationExportApproval:
        policy = self.policy.require(target.report.org_id, target.scope.now)
        if format == "pdf" and (policy.pdf is None or (generate and not pdf.pdf_available(policy.pdf.font_path))):
            raise ProductError(503, "EXPORT_POLICY_UNAVAILABLE", "签发报告的 PDF 版式或字体当前不可用。")
        return policy

    @staticmethod
    def binding(
        target: ReportExportTarget, policy: OrganizationExportApproval, format: ReportFormat
    ) -> ReportExportBinding:
        layout = policy.pdf if format == "pdf" else None
        return ReportExportBinding(
            reader=target.scope.permit,
            signed_hash=target.signed_hash,
            policy_ref=policy.policy_ref,
            policy_revision=policy.policy_revision,
            layout_approval_ref=layout.layout_approval_ref if layout is not None else None,
            pdf_layout=ReportExportLayout(layout_id=layout.layout_id, font_path=layout.font_path) if layout else None,
        )

    def check_binding(
        self, job: ReportExportJob, target: ReportExportTarget, policy: OrganizationExportApproval
    ) -> None:
        current = self.binding(target, policy, job.view.format)
        if job.binding.pdf_layout is None:
            current = current.model_copy(update={"pdf_layout": None})
        if current != job.binding:
            raise ProductError(403, "GRANT_DENIED", "该报告导出原有的授权或批准范围已经变更，请重新申请。")

    def for_worker(
        self, conn: sqlite3.Connection, job: ReportExportJob, *, generate: bool = False
    ) -> tuple[ReportExportTarget, OrganizationExportApproval, datetime]:
        now = self.access.clock()
        if now >= job.view.expires_at:
            raise expired()
        requester = str(job.view.requester_id)
        active = conn.execute(
            "SELECT 1 FROM identity_sessions WHERE session_id=? AND user_id=? AND revoked_at IS NULL AND expires_at>?",
            (job.session_id, requester, now.timestamp()),
        ).fetchone()
        if active is None:
            raise ProductError(401, "SESSION_EXPIRED", "提交报告导出的会话已失效。")
        identity = self.access.identities.identity(conn, requester, now=now)
        version = job.view.filter_snapshot.report_version_id
        report, signed_hash = signed_version(conn, version, job.view.child_id)
        org = UUID(job.binding.reader.org_id) if job.binding.reader.org_id is not None else None
        scope = self.reports.read_identity(conn, identity, report.child_id, org, report.org_id, version)
        self.eligible(scope)
        target = ReportExportTarget(report, signed_hash, scope)
        policy = self.require_policy(target, job.view.format, generate=generate)
        self.check_binding(job, target, policy)
        end = min(job.view.expires_at, deadline(conn, target, policy, job.created_at))
        if scope.now >= end:
            raise expired()
        return target, policy, end
