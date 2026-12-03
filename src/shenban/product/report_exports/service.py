import sqlite3
from dataclasses import dataclass
from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_exports.authority import expired
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.report_exports import repository
from shenban.product.report_exports.authority import ReportExportAccess, ReportExportTarget, deadline
from shenban.product.report_exports.keys import reject_other_export_key
from shenban.product.report_exports.models import (
    CreateReportExport,
    ReportExportOptions,
    ReportExportRequest,
    ReportFormat,
)
from shenban.product.reports.service import Reports


@dataclass(frozen=True)
class ReportDownload:
    format: ReportFormat
    payload: bytes


class ReportExports:
    def __init__(self, reports: Reports) -> None:
        self.reports = reports
        self.access = reports.access
        self.authority = ReportExportAccess(self.access, reports.permissions)
        with connect(self.access.settings) as conn:
            conn.executescript(repository.SCHEMA)

    def options(self, session: ActiveSession, version_id: UUID, org_id: UUID | None) -> ReportExportOptions:
        with self.reports.transaction() as conn:
            return self.authority.options(self.authority.use_version(conn, session, version_id, org_id))

    def verified_status(
        self, conn: sqlite3.Connection, job: repository.ReportExportJob, target: ReportExportTarget
    ) -> ReportExportRequest:
        now = target.scope.now
        if now >= job.view.expires_at or job.view.status == "expired":
            if (target.scope.permit, target.signed_hash) != (job.binding.reader, job.binding.signed_hash):
                raise self.reports.permissions.grants.denied()
            return repository.expire(conn, job, now, job.view.expires_at)
        policy = self.authority.require_policy(target, job.view.format)
        self.authority.check_binding(job, target, policy)
        return repository.expire(conn, job, now, deadline(conn, target, policy, job.created_at))

    def create(
        self, session: ActiveSession, body: CreateReportExport, org_id: UUID | None, key: UUID, request_id: str
    ) -> ReportExportRequest:
        scope_key = str(org_id) if org_id is not None else "guardian"
        digest = secret_digest(f"{scope_key}:{body.model_dump_json()}")
        with self.reports.transaction(write=True) as conn:
            target = self.authority.use_version(conn, session, body.filters.report_version_id, org_id, body.child_id)
            requester = target.scope.identity.user_id
            now = target.scope.now
            reject_other_export_key(conn, "product_expression_exports", requester, key)
            reject_other_export_key(conn, "product_organization_metric_exports", requester, key)
            reject_other_export_key(conn, "product_ops_log_exports", requester, key)
            existing = repository.replay(conn, requester, key, digest)
            if existing is not None:
                return self.verified_status(conn, existing, target)
            policy = self.authority.require_policy(target, body.format, generate=True)
            end = deadline(conn, target, policy, now)
            if now >= end:
                raise expired()
            view = ReportExportRequest(
                export_id=uuid4(),
                requester_id=UUID(requester),
                child_id=body.child_id,
                filter_snapshot=body.filters,
                format=body.format,
                purpose=body.purpose,
                status="queued",
                expires_at=end,
                revision=1,
            )
            repository.insert(
                conn,
                repository.ReportExportJob(
                    view, self.authority.binding(target, policy, body.format), session.session_id, request_id, now
                ),
                key,
                digest,
            )
            return view

    def current(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        export_id: UUID,
        org_id: UUID | None,
    ) -> tuple[repository.ReportExportJob, ReportExportRequest] | None:
        job = repository.lookup(conn, export_id, session.identity.user_id)
        if job is None:
            return None
        requested_org = str(org_id) if org_id is not None else None
        if requested_org != job.binding.reader.org_id:
            raise self.reports.permissions.grants.denied()
        target = self.authority.use_version(
            conn, session, job.view.filter_snapshot.report_version_id, org_id, job.view.child_id
        )
        return job, self.verified_status(conn, job, target)

    def status(self, session: ActiveSession, export_id: UUID, org_id: UUID | None) -> ReportExportRequest | None:
        with self.reports.transaction(write=True) as conn:
            current = self.current(conn, session, export_id, org_id)
            return current[1] if current is not None else None

    def download(
        self, session: ActiveSession, export_id: UUID, org_id: UUID | None, request_id: str
    ) -> ReportDownload | None:
        with self.reports.transaction(write=True) as conn:
            current = self.current(conn, session, export_id, org_id)
            if current is None:
                return None
            _, view = current
            if view.status == "completed":
                file_ref = view.file_ref
                payload = conn.execute(
                    "SELECT payload FROM product_report_exports WHERE export_id=? AND file_ref=?",
                    (str(export_id), str(file_ref)),
                ).fetchone()
                checked = self.current(conn, session, export_id, org_id)
                if checked is None:
                    raise ProductError(503, "SERVICE_UNAVAILABLE", "暂时无法核对本次报告附件。")
                job, view = checked
                now = self.access.clock()
                if view.status == "completed" and now >= view.expires_at:
                    view = repository.expire(conn, job, now, view.expires_at)
                if view.status == "completed":
                    if view.file_ref != file_ref or payload is None or not isinstance(payload[0], bytes):
                        raise ProductError(503, "SERVICE_UNAVAILABLE", "本次报告导出文件暂时无法读取。")
                    repository.audit(conn, job, view, now, "downloaded", ("fileRef",), request_id=request_id)
                    return ReportDownload(view.format, payload[0])
        if view.status == "expired":
            raise expired()
        raise ProductError(409, "STATE_TRANSITION_INVALID", "还没有可下载的报告文件。")
