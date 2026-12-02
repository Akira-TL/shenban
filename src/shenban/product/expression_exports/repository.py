import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.expression_exports.models import ExportBinding, ExportRequest, ExportStatus
from shenban.product.expression_records.models import EffectiveFilters, RecordFilters

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_expression_exports (
    export_id TEXT PRIMARY KEY,
    requester_id TEXT NOT NULL,
    child_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    filter_json TEXT NOT NULL,
    selection_json TEXT NOT NULL,
    timezone TEXT NOT NULL,
    binding_json TEXT NOT NULL,
    purpose TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','completed','failed','expired')),
    revision INTEGER NOT NULL DEFAULT 1,
    lease_until REAL,
    file_ref TEXT UNIQUE,
    payload BLOB,
    error_code TEXT,
    UNIQUE(requester_id, operation_id),
    CHECK ((status = 'running') = (lease_until IS NOT NULL)),
    CHECK ((status = 'completed') = (file_ref IS NOT NULL)),
    CHECK ((file_ref IS NULL) = (payload IS NULL)),
    CHECK ((status = 'failed') = (error_code IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS product_expression_exports_queue ON product_expression_exports(created_at, export_id)
    WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS product_expression_exports_expiry ON product_expression_exports(expires_at)
    WHERE status <> 'expired';
CREATE INDEX IF NOT EXISTS product_expression_exports_child_cache ON product_expression_exports(child_id)
    WHERE status='completed';
"""

JOB_COLUMNS = (
    "export_id,requester_id,child_id,session_id,request_id,filter_json,selection_json,timezone,binding_json,"
    "purpose,created_at,expires_at,status,revision,file_ref,error_code"
)


@dataclass(frozen=True)
class ExportJob:
    view: ExportRequest
    binding: ExportBinding
    selection: EffectiveFilters
    timezone: str
    session_id: str
    request_id: str
    created_at: datetime


def row_job(row: sqlite3.Row) -> ExportJob:
    return ExportJob(
        view=ExportRequest(
            export_id=row["export_id"],
            requester_id=row["requester_id"],
            child_id=row["child_id"],
            resource_type="expression_records",
            filter_snapshot=RecordFilters.model_validate_json(row["filter_json"]),
            format="json",
            purpose=row["purpose"],
            status=row["status"],
            expires_at=datetime.fromtimestamp(row["expires_at"], UTC),
            file_ref=row["file_ref"],
            error_code=row["error_code"],
            revision=row["revision"],
        ),
        binding=ExportBinding.model_validate_json(row["binding_json"]),
        selection=EffectiveFilters.model_validate_json(row["selection_json"]),
        timezone=row["timezone"],
        session_id=row["session_id"],
        request_id=row["request_id"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
    )


def lookup(connection: sqlite3.Connection, export_id: UUID, requester_id: str | None = None) -> ExportJob | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        f"SELECT {JOB_COLUMNS} FROM product_expression_exports WHERE export_id=? AND (? IS NULL OR requester_id=?)",
        (str(export_id), requester_id, requester_id),
    ).fetchone()
    return None if row is None else row_job(row)


def replay(connection: sqlite3.Connection, requester: str, key: UUID, digest: str) -> ExportJob | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        f"SELECT {JOB_COLUMNS},request_digest FROM product_expression_exports WHERE requester_id=? AND operation_id=?",
        (requester, str(key)),
    ).fetchone()
    if row is None:
        return None
    if row["request_digest"] != digest:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于不同的导出申请。")
    return row_job(row)


def audit(
    connection: sqlite3.Connection,
    view: ExportRequest,
    now: datetime,
    request_id: str,
    action: str,
    fields: tuple[str, ...],
) -> None:
    diff = AuditDiff(fields=fields, revision=view.revision)
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,action,diff,"
        "request_id,server_time,result) VALUES (?,?,?,'expression_export',?,?,?,?,?,?)",
        (
            str(uuid4()),
            str(view.requester_id),
            str(view.child_id),
            str(view.export_id),
            action,
            diff.model_dump_json(by_alias=True),
            request_id,
            now.timestamp(),
            view.status,
        ),
    )


def insert(connection: sqlite3.Connection, job: ExportJob, key: UUID, digest: str) -> None:
    view = job.view
    connection.execute(
        "INSERT INTO product_expression_exports (export_id,requester_id,child_id,session_id,operation_id,request_id,"
        "request_digest,filter_json,selection_json,timezone,binding_json,purpose,created_at,expires_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            str(view.export_id),
            str(view.requester_id),
            str(view.child_id),
            job.session_id,
            str(key),
            job.request_id,
            digest,
            view.filter_snapshot.model_dump_json(),
            job.selection.model_dump_json(),
            job.timezone,
            job.binding.model_dump_json(),
            view.purpose,
            job.created_at.timestamp(),
            view.expires_at.timestamp(),
        ),
    )
    audit(
        connection,
        view,
        job.created_at,
        job.request_id,
        "expression_export.requested",
        ("filterSnapshot", "purpose", "status"),
    )


def transition(
    connection: sqlite3.Connection,
    job: ExportJob,
    status: ExportStatus,
    now: datetime,
    *,
    lease_until: float | None = None,
    payload: bytes | None = None,
    error_code: str | None = None,
) -> ExportRequest:
    original = job.view
    file_ref = uuid4() if payload is not None else None
    current = original.model_copy(
        update={"status": status, "file_ref": file_ref, "error_code": error_code, "revision": original.revision + 1}
    )
    changed = connection.execute(
        "UPDATE product_expression_exports SET status=?,revision=?,file_ref=?,payload=?,lease_until=?,error_code=? "
        "WHERE export_id=? AND revision=?",
        (
            status,
            current.revision,
            str(file_ref) if file_ref else None,
            payload,
            lease_until,
            error_code,
            str(current.export_id),
            original.revision,
        ),
    )
    if changed.rowcount != 1:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "导出任务的状态已变更。")
    fields = ("status", "fileRef") if current.file_ref != original.file_ref else ("status",)
    audit(connection, current, now, job.request_id, f"expression_export.{status}", fields)
    return current


def expire(connection: sqlite3.Connection, job: ExportJob, now: datetime, deadline: datetime) -> ExportRequest:
    view = job.view
    if view.status == "expired":
        return view
    if deadline < view.expires_at:
        connection.execute(
            "UPDATE product_expression_exports SET expires_at=? WHERE export_id=?",
            (deadline.timestamp(), str(view.export_id)),
        )
        view = view.model_copy(update={"expires_at": deadline})
        job = replace(job, view=view)
    if now >= view.expires_at:
        return transition(connection, job, "expired", now)
    return view


def shorten_synthetic_expiries(connection: sqlite3.Connection, seconds: int) -> None:
    connection.execute(
        "UPDATE product_expression_exports SET expires_at=created_at+? WHERE expires_at>created_at+? "
        "AND status<>'expired' AND json_extract(binding_json,'$.data_origin')='synthetic'",
        (seconds, seconds),
    )


def expire_due(connection: sqlite3.Connection, now: datetime) -> None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    rows = cursor.execute(
        f"SELECT {JOB_COLUMNS} FROM product_expression_exports WHERE status<>'expired' AND expires_at<=? "
        "ORDER BY expires_at LIMIT 64",
        (now.timestamp(),),
    ).fetchall()
    for row in rows:
        transition(connection, row_job(row), "expired", now)


def invalidate_record_exports(connection: sqlite3.Connection, child: UUID, record: UUID, now: datetime) -> int:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    affected = cursor.execute(
        f"SELECT {JOB_COLUMNS} FROM product_expression_exports WHERE child_id=? AND status='completed' "
        "AND EXISTS (SELECT 1 FROM json_each(CAST(payload AS TEXT),'$.records') "
        "WHERE json_extract(value,'$.recordId')=?)",
        (str(child), str(record)),
    ).fetchall()
    for row in affected:
        expire(connection, row_job(row), now, now)
    return len(affected)


def invalidate_deletion_exports(
    connection: sqlite3.Connection,
    child: UUID,
    job_id: str,
    now: datetime,
    *,
    accepted_ids: tuple[UUID, ...] | None = None,
) -> tuple[UUID, ...]:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    selected = None if accepted_ids is None else json.dumps(tuple(map(str, accepted_ids)))
    affected = cursor.execute(
        f"SELECT {JOB_COLUMNS} FROM product_expression_exports WHERE child_id=? "
        "AND status<>'expired' AND ((? IS NOT NULL AND export_id IN (SELECT value FROM json_each(?))) OR "
        "(? IS NULL AND status IN ('queued','running') AND EXISTS ("
        "SELECT 1 FROM product_data_deletion_expressions d WHERE d.job_id=? AND d.record_id IS NOT NULL)) "
        "OR (status='completed' "
        "AND EXISTS (SELECT 1 FROM json_each(CAST(payload AS TEXT),'$.records') item "
        "JOIN product_data_deletion_expressions d ON d.record_id=json_extract(item.value,'$.recordId') "
        "WHERE d.job_id=?)))",
        (str(child), selected, selected, selected, job_id, job_id),
    ).fetchall()
    for row in affected:
        expire(connection, row_job(row), now, now)
        connection.execute(
            "UPDATE product_expression_exports SET filter_json=json_set(filter_json,'$.q',''), "
            "selection_json=json_set(selection_json,'$.q',''),purpose=? WHERE export_id=? AND status='expired'",
            ("资料删除后已清理", row["export_id"]),
        )
    return tuple(UUID(row["export_id"]) for row in affected)


def includes_removed_record(connection: sqlite3.Connection, payload: bytes) -> bool:
    matched = connection.execute(
        "SELECT 1 FROM json_each(CAST(? AS TEXT),'$.records') AS entry "
        "WHERE json_extract(entry.value,'$.recordId') IN ("
        "SELECT record_id FROM product_expression_record_deletions "
        "UNION ALL SELECT record_id FROM product_data_deletion_expressions) LIMIT 1",
        (payload,),
    ).fetchone()
    return matched is not None


def next_job(connection: sqlite3.Connection, now: datetime) -> ExportJob | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        f"SELECT {JOB_COLUMNS} FROM product_expression_exports WHERE expires_at>? AND "
        "status IN ('queued','running') AND (status='queued' OR lease_until<=?) ORDER BY created_at,export_id LIMIT 1",
        (now.timestamp(), now.timestamp()),
    ).fetchone()
    return None if row is None else row_job(row)
