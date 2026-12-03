import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.expression_exports.models import ExportStatus
from shenban.product.report_exports.models import ReportExportBinding, ReportExportRequest, ReportSelection

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_report_exports (
    export_id TEXT PRIMARY KEY,
    requester_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    report_version_id TEXT NOT NULL REFERENCES product_report_versions(report_version_id) ON DELETE CASCADE,
    binding_json TEXT NOT NULL,
    format TEXT NOT NULL CHECK (format IN ('json','pdf')),
    purpose TEXT NOT NULL,
    session_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','completed','failed','expired')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    lease_until REAL,
    file_ref TEXT UNIQUE,
    payload BLOB,
    error_code TEXT,
    UNIQUE (requester_id,operation_id),
    CHECK ((status='running')=(lease_until IS NOT NULL)),
    CHECK ((status='completed')=(file_ref IS NOT NULL)),
    CHECK ((file_ref IS NULL)=(payload IS NULL)),
    CHECK ((status='failed')=(error_code IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS product_report_exports_queue ON product_report_exports(created_at,export_id)
    WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS product_report_exports_expiry ON product_report_exports(expires_at)
    WHERE status<>'expired';
CREATE INDEX IF NOT EXISTS product_report_exports_child ON product_report_exports(child_id);
"""

COLUMNS = (
    "export_id,requester_id,child_id,report_version_id,binding_json,format,purpose,session_id,request_id,"
    "created_at,expires_at,status,revision,file_ref,error_code"
)


@dataclass(frozen=True)
class ReportExportJob:
    view: ReportExportRequest
    binding: ReportExportBinding
    session_id: str
    request_id: str
    created_at: datetime


def row_job(row: sqlite3.Row) -> ReportExportJob:
    report_id = UUID(row["report_version_id"])
    view = ReportExportRequest(
        export_id=row["export_id"],
        requester_id=row["requester_id"],
        child_id=row["child_id"],
        filter_snapshot=ReportSelection(report_version_id=report_id),
        format=row["format"],
        purpose=row["purpose"],
        status=row["status"],
        expires_at=datetime.fromtimestamp(row["expires_at"], UTC),
        file_ref=row["file_ref"],
        error_code=row["error_code"],
        revision=row["revision"],
    )
    binding = ReportExportBinding.model_validate_json(row["binding_json"])
    if (binding.reader.actor_id, binding.reader.child_id, binding.reader.resource_id) != (
        str(view.requester_id),
        str(view.child_id),
        str(report_id),
    ):
        raise sqlite3.IntegrityError("报告导出记录与授权绑定不一致")
    return ReportExportJob(
        view, binding, row["session_id"], row["request_id"], datetime.fromtimestamp(row["created_at"], UTC)
    )


def lookup(conn: sqlite3.Connection, export_id: UUID, requester: str | None = None) -> ReportExportJob | None:
    row = conn.execute(
        f"SELECT {COLUMNS} FROM product_report_exports WHERE export_id=? AND (? IS NULL OR requester_id=?)",
        (str(export_id), requester, requester),
    ).fetchone()
    return row_job(row) if row is not None else None


def replay(conn: sqlite3.Connection, requester: str, key: UUID, digest: str) -> ReportExportJob | None:
    row = conn.execute(
        f"SELECT {COLUMNS},request_digest FROM product_report_exports WHERE requester_id=? AND operation_id=?",
        (requester, str(key)),
    ).fetchone()
    if row is None:
        return None
    if digest != row["request_digest"]:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于不同的导出申请。")
    return row_job(row)


def audit(
    conn: sqlite3.Connection,
    job: ReportExportJob,
    view: ReportExportRequest,
    now: datetime,
    action: str,
    fields: tuple[str, ...],
    *,
    request_id: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) VALUES (?,?,?,?,'report_export',?,?,?,'service',?,?,?)",
        (
            str(uuid4()),
            str(view.requester_id),
            job.binding.reader.org_id,
            str(view.child_id),
            str(view.export_id),
            f"report_export.{action}",
            AuditDiff(fields=fields, revision=view.revision).model_dump_json(),
            request_id or job.request_id,
            now.timestamp(),
            "failed" if view.status == "failed" else "success",
        ),
    )


def insert(conn: sqlite3.Connection, job: ReportExportJob, key: UUID, digest: str) -> None:
    view = job.view
    conn.execute(
        "INSERT INTO product_report_exports (export_id,requester_id,child_id,report_version_id,binding_json,format,"
        "purpose,session_id,operation_id,request_id,request_digest,created_at,expires_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            str(view.export_id),
            str(view.requester_id),
            str(view.child_id),
            str(view.filter_snapshot.report_version_id),
            job.binding.model_dump_json(),
            view.format,
            view.purpose,
            job.session_id,
            str(key),
            job.request_id,
            digest,
            job.created_at.timestamp(),
            view.expires_at.timestamp(),
        ),
    )
    audit(conn, job, view, job.created_at, "requested", ("filterSnapshot", "purpose", "status"))


def transition(
    conn: sqlite3.Connection,
    job: ReportExportJob,
    status: ExportStatus,
    now: datetime,
    *,
    deadline: datetime | None = None,
    lease_until: float | None = None,
    payload: bytes | None = None,
    error_code: str | None = None,
) -> ReportExportRequest:
    current = job.view
    ref = uuid4() if payload is not None else None
    expires = min(current.expires_at, deadline) if deadline is not None else current.expires_at
    view = current.model_copy(
        update={
            "status": status,
            "expires_at": expires,
            "file_ref": ref,
            "error_code": error_code,
            "revision": current.revision + 1,
        }
    )
    changed = conn.execute(
        "UPDATE product_report_exports SET status=?,expires_at=?,revision=?,file_ref=?,payload=?,lease_until=?,"
        "error_code=? WHERE export_id=? AND revision=?",
        (
            status,
            expires.timestamp(),
            view.revision,
            str(ref) if ref is not None else None,
            payload,
            lease_until,
            error_code,
            str(view.export_id),
            current.revision,
        ),
    )
    if changed.rowcount != 1:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "报告导出任务状态已变更。")
    fields = ("status", "fileRef") if current.file_ref != ref else ("status",)
    audit(conn, job, view, now, status, fields)
    return view


def expire_due(conn: sqlite3.Connection, now: datetime) -> None:
    for row in conn.execute(
        f"SELECT {COLUMNS} FROM product_report_exports WHERE status<>'expired' AND expires_at<=?", (now.timestamp(),)
    ).fetchall():
        transition(conn, row_job(row), "expired", now)


def expire(conn: sqlite3.Connection, job: ReportExportJob, now: datetime, deadline: datetime) -> ReportExportRequest:
    view = job.view
    if view.status == "expired":
        return view
    end = min(deadline, view.expires_at)
    if now >= end:
        return transition(conn, job, "expired", now, deadline=end)
    if end < view.expires_at:
        conn.execute(
            "UPDATE product_report_exports SET expires_at=? WHERE export_id=?",
            (end.timestamp(), str(view.export_id)),
        )
        return view.model_copy(update={"expires_at": end})
    return view


def next_job(conn: sqlite3.Connection, now: datetime) -> ReportExportJob | None:
    row = conn.execute(
        f"SELECT {COLUMNS} FROM product_report_exports WHERE expires_at>? AND "
        "(status='queued' OR (status='running' AND lease_until<=?)) ORDER BY created_at,export_id LIMIT 1",
        (now.timestamp(), now.timestamp()),
    ).fetchone()
    return row_job(row) if row is not None else None


def has_work(conn: sqlite3.Connection, now: datetime) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM product_report_exports WHERE (status<>'expired' AND expires_at<=?) OR status='queued' "
            "OR (status='running' AND lease_until<=?) LIMIT 1",
            (now.timestamp(), now.timestamp()),
        ).fetchone()
        is not None
    )


def _invalidate_receipts(conn: sqlite3.Connection, child_id: str, predicate: str, reference: str, error: str) -> None:
    if (
        conn.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_report_exports'").fetchone()
        is None
    ):
        return
    conn.execute(
        "UPDATE product_report_exports SET status='failed',error_code=?,revision=revision+1,"
        "file_ref=NULL,payload=NULL,lease_until=NULL WHERE child_id=? AND status IN ('queued','running','completed') "
        f"AND {predicate}",
        (error, child_id, reference),
    )


def invalidate_grant(conn: sqlite3.Connection, child_id: str, grant_id: str) -> None:
    _invalidate_receipts(conn, child_id, "json_extract(binding_json,'$.reader.grant_id')=?", grant_id, "GRANT_DENIED")


def invalidate_consent(conn: sqlite3.Connection, child_id: str, consent_id: str) -> None:
    _invalidate_receipts(
        conn,
        child_id,
        "EXISTS(SELECT 1 FROM json_each(binding_json,'$.reader.consent_bindings') "
        "WHERE json_extract(value,'$.consent_id')=?)",
        consent_id,
        "CONSENT_REVOKED",
    )
