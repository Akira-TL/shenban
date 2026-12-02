import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.child_workspace.access import ChildActivity
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import ExpressionSession


@dataclass(frozen=True)
class AccessScope:
    activity: ChildActivity
    service_consent_id: str


@dataclass(frozen=True)
class SubmittedOperation:
    child_id: str
    session_id: UUID
    request_digest: str


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "表达会话资料暂时无法核对，请稍后重试", retryable=True)


@contextmanager
def transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
    except sqlite3.Error:
        raise unavailable() from None


def lookup_operation(connection: sqlite3.Connection, actor_id: str, operation_id: UUID) -> SubmittedOperation | None:
    erased = connection.execute(
        "SELECT 1 FROM product_data_deletion_expressions WHERE actor_id=? AND operation_id=? UNION ALL "
        "SELECT 1 FROM product_expression_recovery_sessions WHERE actor_id=? AND operation_id=? LIMIT 1",
        (actor_id, str(operation_id), actor_id, str(operation_id)),
    ).fetchone()
    if erased is not None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "本次表达资料已进入删除处置")
    row = connection.execute(
        "SELECT child_id, session_id, request_digest FROM product_expression_sessions "
        "WHERE actor_id = ? AND operation_id = ?",
        (actor_id, str(operation_id)),
    ).fetchone()
    if row is None:
        return None
    try:
        return SubmittedOperation(str(row[0]), UUID(str(row[1])), str(row[2]))
    except ValueError:
        raise unavailable() from None


def child_of(connection: sqlite3.Connection, expression: UUID) -> UUID:
    row = connection.execute(
        "SELECT child_id FROM product_expression_sessions WHERE session_id=?", (str(expression),)
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的表达会话")
    return UUID(row[0])


def read_version(
    connection: sqlite3.Connection, scope: AccessScope, session_id: UUID, *, original: bool
) -> ExpressionSession:
    activity = scope.activity
    row = connection.execute(
        "SELECT s.guardian_id, s.family_id, s.service_consent_id, s.data_origin, s.actor_id, "
        "v.snapshot_json, v.revision FROM product_expression_sessions s "
        "LEFT JOIN product_expression_session_versions v ON v.session_id = s.session_id AND (? = 0 OR v.revision = 1) "
        "WHERE s.session_id = ? AND s.child_id = ? AND NOT EXISTS ("
        "SELECT 1 FROM product_expression_record_deletions d WHERE d.session_id=s.session_id"
        ") AND NOT EXISTS (SELECT 1 FROM product_data_deletion_expressions d WHERE d.session_id=s.session_id) "
        "ORDER BY v.revision DESC LIMIT 1",
        (int(original), str(session_id), activity.child_id),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前儿童可读取的表达会话")
    if tuple(row[:4]) != (
        activity.primary_guardian_id,
        activity.family_id,
        scope.service_consent_id,
        activity.data_origin,
    ):
        raise ProductError(403, "GRANT_DENIED", "原表达会话使用的必要服务同意或归属已变化")
    if original and row[4] != activity.actor_id:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有本人可读取的表达操作")
    try:
        view = ExpressionSession.model_validate_json(str(row[5]))
        if (
            view.session_id != session_id
            or str(view.child_id) != activity.child_id
            or str(view.created_by) != row[4]
            or view.data_origin != activity.data_origin
            or view.revision != row[6]
        ):
            raise ValueError
        return view
    except ValueError:
        raise unavailable() from None


def append_version(connection: sqlite3.Connection, view: ExpressionSession) -> None:
    connection.execute(
        "INSERT INTO product_expression_session_versions (session_id,revision,snapshot_json) VALUES (?,?,?)",
        (str(view.session_id), view.revision, view.model_dump_json(by_alias=True)),
    )


def save(
    connection: sqlite3.Connection,
    scope: AccessScope,
    view: ExpressionSession,
    operation_id: UUID,
    digest: str,
    request_id: str,
) -> None:
    activity = scope.activity
    connection.execute(
        "INSERT INTO product_expression_sessions "
        "(session_id,child_id,actor_id,guardian_id,family_id,service_consent_id,data_origin,"
        "operation_id,request_digest) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            str(view.session_id),
            activity.child_id,
            activity.actor_id,
            activity.primary_guardian_id,
            activity.family_id,
            scope.service_consent_id,
            activity.data_origin,
            str(operation_id),
            digest,
        ),
    )
    append_version(connection, view)
    if view.recording_id is not None:
        connection.execute(
            "INSERT INTO product_expression_recording_sources (session_id,recording_id) VALUES (?,?)",
            (str(view.session_id), str(view.recording_id)),
        )
    diff = AuditDiff(fields=("source", "sceneId", "status"), revision=view.revision)
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,action,diff,"
        "purpose,request_id,server_time,result) VALUES (?,?,NULL,?,'expression_session',?,'expression_session.created',"
        "?,'service',?,?,'success')",
        (
            str(uuid4()),
            activity.actor_id,
            activity.child_id,
            str(view.session_id),
            diff.model_dump_json(by_alias=True),
            request_id,
            view.created_at.timestamp(),
        ),
    )
