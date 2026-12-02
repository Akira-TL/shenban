import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.expression_sessions.recognition.models import RecognitionJob
from shenban.product.expression_sessions.repository import unavailable
from shenban.product.recording_uploads.models import UploadBinding

SCHEMA = """
CREATE TABLE IF NOT EXISTS expression_recognition_jobs (
    job_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES product_expression_sessions(session_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    requested_revision INTEGER NOT NULL,
    recognition_revision INTEGER NOT NULL,
    parent_job_id TEXT REFERENCES expression_recognition_jobs(job_id),
    retry_reason TEXT,
    authority_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','cancelled')),
    result_revision INTEGER,
    error_code TEXT,
    model_version TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    deadline REAL NOT NULL,
    revision INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    lease_id TEXT,
    lease_until REAL,
    UNIQUE(actor_id,operation_id)
);
CREATE INDEX IF NOT EXISTS expression_recognition_jobs_queue
    ON expression_recognition_jobs(status,created_at);
CREATE TABLE IF NOT EXISTS expression_recognition_cancellations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    session_id TEXT NOT NULL REFERENCES product_expression_sessions(session_id),
    expected_revision INTEGER NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
"""


@dataclass(frozen=True)
class Work:
    view: RecognitionJob
    authority: UploadBinding
    requested_revision: int
    recognition_revision: int
    retry_reason: str | None
    request_id: str
    deadline: datetime
    lease_id: str | None


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可以读取的识别任务或表达会话")


def conflict() -> ProductError:
    return ProductError(409, "REVISION_CONFLICT", "表达状态已变化，请重新读取后操作")


def lookup(connection: sqlite3.Connection, job_id: UUID) -> Work | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute("SELECT * FROM expression_recognition_jobs WHERE job_id = ?", (str(job_id),)).fetchone()
    if row is None:
        return None
    try:
        authority = UploadBinding.model_validate_json(row["authority_json"])
        if authority.actor_id != row["actor_id"] or authority.purpose != "service":
            raise ValueError
        view = RecognitionJob(
            job_id=row["job_id"],
            session_id=row["session_id"],
            child_id=UUID(authority.child_id),
            status=row["status"],
            parent_job_id=row["parent_job_id"],
            result_ref=row["session_id"] if row["result_revision"] is not None else None,
            result_revision=row["result_revision"],
            error_code=row["error_code"],
            model_version=row["model_version"],
            created_at=datetime.fromtimestamp(row["created_at"], UTC),
            updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
            revision=row["revision"],
        )
        return Work(
            view,
            authority,
            row["requested_revision"],
            row["recognition_revision"],
            row["retry_reason"],
            row["request_id"],
            datetime.fromtimestamp(row["deadline"], UTC),
            row["lease_id"],
        )
    except (ValueError, TypeError):
        raise unavailable() from None


def by_operation(connection: sqlite3.Connection, actor_id: str, operation_id: UUID) -> Work | None:
    row = connection.execute(
        "SELECT job_id FROM expression_recognition_jobs WHERE actor_id=? AND operation_id=?",
        (actor_id, str(operation_id)),
    ).fetchone()
    return lookup(connection, UUID(row[0])) if row else None


def child_of(connection: sqlite3.Connection, expression: UUID) -> UUID:
    row = connection.execute(
        "SELECT child_id FROM product_expression_sessions WHERE session_id=?", (str(expression),)
    ).fetchone()
    if row is None:
        raise missing()
    return UUID(row[0])


def latest(connection: sqlite3.Connection, expression: UUID) -> ExpressionSession:
    row = connection.execute(
        "SELECT snapshot_json FROM product_expression_session_versions "
        "WHERE session_id=? ORDER BY revision DESC LIMIT 1",
        (str(expression),),
    ).fetchone()
    if row is None:
        raise missing()
    try:
        view = ExpressionSession.model_validate_json(row[0])
        if view.session_id != expression:
            raise ValueError
        return view
    except ValueError:
        raise unavailable() from None


def audit(
    connection: sqlite3.Connection, view: ExpressionSession, action: str, request_id: str, *, failed: bool = False
) -> None:
    data = AuditDiff(fields=("status",), revision=view.revision)
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,action,diff,"
        "purpose,request_id,server_time,result) VALUES (?,?,NULL,?,'expression_session',?,?,?,'service',?,?,?)",
        (
            str(uuid4()),
            str(view.created_by),
            str(view.child_id),
            str(view.session_id),
            action,
            data.model_dump_json(by_alias=True),
            request_id,
            view.updated_at.timestamp(),
            "failure" if failed else "success",
        ),
    )
