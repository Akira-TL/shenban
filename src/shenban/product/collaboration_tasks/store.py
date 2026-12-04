import base64
import binascii
import sqlite3
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.collaboration_tasks.authority import Scope
from shenban.product.collaboration_tasks.models import (
    AssignedEvent,
    Change,
    CollaborationUpdate,
    CursorKind,
    HistoryState,
    Listing,
    ListPosition,
)
from shenban.product.errors import ProductError

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_collaborations (
    collaboration_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    child_id TEXT NOT NULL,
    title TEXT NOT NULL,
    note TEXT,
    owner_id TEXT NOT NULL,
    owner_name TEXT NOT NULL,
    deadline TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('open','in_progress','closed')),
    result TEXT,
    revision INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS product_collaborations_organization
ON product_collaborations(org_id,created_at DESC,collaboration_id DESC);
CREATE INDEX IF NOT EXISTS product_collaborations_child
ON product_collaborations(org_id,child_id,status,created_at DESC,collaboration_id DESC);
CREATE TABLE IF NOT EXISTS product_collaboration_history (
    collaboration_id TEXT NOT NULL REFERENCES product_collaborations(collaboration_id),
    revision INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL,
    PRIMARY KEY(collaboration_id,revision)
);
CREATE TABLE IF NOT EXISTS product_collaboration_operations (
    actor_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    collaboration_id TEXT NOT NULL REFERENCES product_collaborations(collaboration_id),
    response_json TEXT NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
"""

USABLE_CHILDREN = """
SELECT c.child_id, c.created_at
FROM product_children c WHERE c.status='active' AND c.data_origin=?
AND NOT EXISTS (SELECT 1 FROM product_data_deletion_children d WHERE d.child_id=c.child_id)
AND EXISTS (
    SELECT 1 FROM product_grants g WHERE g.child_id=c.child_id AND g.status='active'
    AND ((g.subject_type='organization' AND g.subject_id=?) OR (g.subject_type='person' AND g.subject_id=?))
)
"""


def decode_cursor(encoded: str | None, scope: Scope, listing: Listing, kind: CursorKind) -> ListPosition | None:
    if encoded is None:
        return None
    try:
        raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        value = ListPosition.model_validate_json(raw)
        if (str(value.actor_id), str(value.org_id), value.listing, value.kind) != (
            scope.identity.user_id,
            scope.org_id,
            listing,
            kind,
        ):
            raise ValueError
        return value
    except (ValueError, binascii.Error):
        raise ProductError(422, "VALIDATION_FAILED", "列表位置与当前机构、账号或筛选条件不一致。") from None


def encode_cursor(position: ListPosition) -> str:
    return base64.urlsafe_b64encode(position.model_dump_json().encode()).decode().rstrip("=")


def row(connection: sqlite3.Connection, org_id: str, identifier: UUID) -> sqlite3.Row | None:
    result: sqlite3.Row | None = connection.execute(
        "SELECT * FROM product_collaborations WHERE org_id=? AND collaboration_id=?",
        (org_id, str(identifier)),
    ).fetchone()
    return result


def state(record: sqlite3.Row) -> HistoryState:
    return HistoryState(
        owner_id=record["owner_id"],
        owner_name=record["owner_name"],
        deadline=record["deadline"],
        status=record["status"],
        result=record["result"],
    )


def instant(value: float) -> datetime:
    return datetime.fromtimestamp(value, UTC)


def operation_receipt(connection: sqlite3.Connection, scope: Scope, key: UUID) -> CollaborationUpdate | None:
    stored = connection.execute(
        "SELECT collaboration_id,response_json FROM product_collaboration_operations "
        "WHERE actor_id=? AND operation_id=? AND org_id=?",
        (scope.identity.user_id, str(key), scope.org_id),
    ).fetchone()
    if stored is None:
        return None
    outcome = CollaborationUpdate.model_validate_json(stored["response_json"])
    snapshot = outcome.collaboration
    if (str(snapshot.collaboration_id), str(snapshot.org_id)) != (stored["collaboration_id"], scope.org_id):
        return None
    return outcome


def replay(
    connection: sqlite3.Connection,
    scope: Scope,
    key: UUID,
    digest: str,
) -> CollaborationUpdate | None:
    stored = connection.execute(
        "SELECT org_id,digest,response_json FROM product_collaboration_operations WHERE actor_id=? AND operation_id=?",
        (scope.identity.user_id, str(key)),
    ).fetchone()
    if stored is None:
        return None
    if (stored["org_id"], stored["digest"]) != (scope.org_id, digest):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此提交编号已用于不同的事项操作。")
    return CollaborationUpdate.model_validate_json(stored["response_json"])


def remember(
    connection: sqlite3.Connection,
    scope: Scope,
    key: UUID,
    digest: str,
    outcome: CollaborationUpdate,
) -> None:
    connection.execute(
        "INSERT INTO product_collaboration_operations "
        "(actor_id,operation_id,org_id,digest,collaboration_id,response_json) VALUES (?,?,?,?,?,?)",
        (
            scope.identity.user_id,
            str(key),
            scope.org_id,
            digest,
            str(outcome.collaboration.collaboration_id),
            outcome.model_dump_json(),
        ),
    )


def record_change(
    connection: sqlite3.Connection,
    scope: Scope,
    task: UUID,
    child: UUID,
    change: Change,
    fields: tuple[str, ...],
    action: str,
    request_id: str,
    *,
    assigned: bool = False,
) -> None:
    connection.execute(
        "INSERT INTO product_collaboration_history VALUES (?,?,?)",
        (str(task), change.revision, change.model_dump_json()),
    )
    diff = AuditDiff(fields=fields, revision=change.revision)
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) "
        "VALUES (?,?,?,?, 'collaboration',?,?,?, 'service',?,?,'success')",
        (
            str(uuid4()),
            scope.identity.user_id,
            scope.org_id,
            str(child),
            str(task),
            action,
            diff.model_dump_json(by_alias=True),
            request_id,
            change.occurred_at.timestamp(),
        ),
    )
    if assigned:
        event = AssignedEvent(
            collaboration_id=task,
            org_id=UUID(scope.org_id),
            owner_id=change.after.owner_id,
            revision=change.revision,
        )
        connection.execute(
            "INSERT INTO product_outbox "
            "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
            "VALUES (?,'collaboration.assigned',?,?,?,?,?)",
            (
                str(uuid4()),
                str(task),
                str(child),
                change.revision,
                change.occurred_at.timestamp(),
                event.model_dump_json(by_alias=True),
            ),
        )
