import json
from dataclasses import dataclass
from datetime import UTC, datetime
from sqlite3 import Connection, Row
from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError

from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.store import secret_digest
from shenban.product.plan_batches.models import Accepted, BatchSummary, FrozenTarget, OperationKind
from shenban.product.plan_batches.schema import INSERT_FAILURE_EVENT, ITEM_FAILED
from shenban.product.plans.models import PlanVersion
from shenban.product.plans.store import stored_version

BATCHES = (
    "SELECT b.*,p.actor_id,p.org_id,p.group_id,p.template_json,p.template_version_id,p.effective_at "
    "FROM product_plan_batches b JOIN product_plan_batch_previews p USING(preview_hash)"
)
ATTEMPTS = (
    "SELECT a.*,o.kind,o.sequence,o.batch_id FROM product_plan_batch_attempts a "
    "JOIN product_plan_batch_operations o USING(operation_id)"
)
LATEST = " WHERE o.batch_id=? ORDER BY o.sequence DESC,a.child_id"
DISPATCH = (
    "FROM product_plan_batch_dispatch d JOIN product_plan_batch_operations o USING(operation_id) "
    "JOIN product_plan_batches b USING(batch_id) JOIN product_plan_batch_previews p USING(preview_hash) "
)
DISPATCH_SESSIONS = DISPATCH + "JOIN identity_sessions s ON s.session_id=d.session_id AND s.user_id=o.actor_id "
LIVE_DISPATCH_SESSION = (
    "o.actor_id=p.actor_id AND s.revoked_at IS NULL AND s.expires_at>? "
    "AND NOT EXISTS(SELECT 1 FROM product_child_principals WHERE actor_id=s.user_id) "
)
ATTEMPT_FAILURE_EVENT = INSERT_FAILURE_EVENT.format(
    event_id="?",
    occurred_at="?",
    error_code="?",
    predicate="a.operation_id=? AND a.child_id=? AND o.batch_id=? AND a.state='failed'",
)
EVENT_ERROR_CODES = frozenset(
    {
        "GRANT_DENIED",
        "IDEMPOTENCY_MISMATCH",
        "PLAN_PREVIEW_CHANGED",
        "RESOURCE_EXPIRED",
        "RESOURCE_NOT_FOUND",
        "REVISION_CONFLICT",
        "SERVICE_UNAVAILABLE",
        "SESSION_EXPIRED",
        "STATE_TRANSITION_INVALID",
        "VALIDATION_FAILED",
    }
)
WITHDRAWAL_EVENT_ERROR_CODES = frozenset({"AUTHORITY_CHANGED", "WITHDRAWAL_FAILED"})


@dataclass(frozen=True)
class DispatchClaim:
    receipt: Accepted
    actor_id: str
    org_id: str
    session_id: str
    generation: int
    failures: int


class BatchFailurePayload(ApiModel):
    org_id: UUID
    batch_operation_id: UUID
    item_id: UUID
    operation_kind: OperationKind
    error_code: str


def fingerprint(value: ApiModel) -> str:
    return secret_digest(json.dumps(value.model_dump(mode="json"), sort_keys=True, ensure_ascii=False))


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的计划批次或预览")


def changed() -> ProductError:
    return ProductError(409, "PLAN_PREVIEW_CHANGED", "模板、预览或分发条件已变化，请重新核对")


def invalid_state(message: str) -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", message)


def reused() -> ProductError:
    return ProductError(409, "IDEMPOTENCY_MISMATCH", "此提交标识已用于不同的机构或批次操作")


def template(conn: Connection, template_id: UUID) -> PlanVersion:
    row = conn.execute("SELECT * FROM product_plan_versions WHERE plan_version_id=?", (str(template_id),)).fetchone()
    if row is None:
        raise missing()
    return stored_version(row)


def batch(conn: Connection, batch_id: UUID, actor: str, org_id: str) -> Row:
    row = conn.execute(
        BATCHES + " WHERE b.batch_id=? AND p.actor_id=? AND p.org_id=?", (str(batch_id), actor, org_id)
    ).fetchone()
    if row is None:
        raise missing()
    return row


def summary(row: Row) -> BatchSummary:
    return BatchSummary(
        batch_id=row["batch_id"],
        org_id=row["org_id"],
        group_id=row["group_id"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        effective_at=row["effective_at"],
        revision=row["revision"],
    )


def targets(conn: Connection, preview_hash: str) -> tuple[FrozenTarget, ...]:
    rows = conn.execute(
        "SELECT frozen_json FROM product_plan_batch_targets WHERE preview_hash=? ORDER BY child_id", (preview_hash,)
    )
    return tuple(FrozenTarget.model_validate_json(row[0]) for row in rows)


def preview(conn: Connection, preview_hash: str, actor: str, org_id: str, session_id: str) -> Row:
    row = conn.execute(
        "SELECT * FROM product_plan_batch_previews WHERE preview_hash=? AND actor_id=? AND org_id=? AND session_id=?",
        (preview_hash, actor, org_id, session_id),
    ).fetchone()
    if row is None:
        raise missing()
    return row


def operation(conn: Connection, operation_id: UUID, batch_id: UUID, actor_id: str) -> Row:
    row = conn.execute(
        "SELECT * FROM product_plan_batch_operations WHERE operation_id=? AND batch_id=? AND actor_id=?",
        (str(operation_id), str(batch_id), actor_id),
    ).fetchone()
    if row is None:
        raise missing()
    return row


def repeated(conn: Connection, actor: str, org_id: str, kind: OperationKind, key: UUID, digest: str) -> Accepted | None:
    row = conn.execute(
        "SELECT o.*,p.org_id FROM product_plan_batch_operations o JOIN product_plan_batches b USING(batch_id) "
        "JOIN product_plan_batch_previews p USING(preview_hash) WHERE o.actor_id=? AND o.kind=? AND o.operation_key=?",
        (actor, kind, str(key)),
    ).fetchone()
    if row is None:
        return None
    if (row["org_id"], row["request_digest"]) != (org_id, digest):
        raise reused()
    return Accepted(batch_id=row["batch_id"], batch_operation_id=row["operation_id"])


def save_operation(
    conn: Connection,
    batch_id: UUID,
    actor: str,
    kind: OperationKind,
    key: UUID,
    request_id: str,
    digest: str,
    effective_at: datetime,
    reason: str | None,
    entries: tuple[FrozenTarget, ...],
    now: datetime,
    *,
    session_id: str,
) -> Accepted:
    if not conn.in_transaction:
        raise ValueError("批次受理与会话绑定必须在同一事务登记")
    operation_id = uuid4()
    conn.execute(
        "INSERT INTO product_plan_batch_operations "
        "(operation_id,batch_id,actor_id,kind,operation_key,request_id,request_digest,effective_at,reason,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            str(operation_id),
            str(batch_id),
            actor,
            kind,
            str(key),
            request_id,
            digest,
            effective_at.isoformat(),
            reason,
            now.timestamp(),
        ),
    )
    conn.executemany(
        "INSERT INTO product_plan_batch_attempts(operation_id,child_id,item_id,frozen_json) VALUES(?,?,?,?)",
        ((str(operation_id), str(item.child_id), str(item.item_id), item.model_dump_json()) for item in entries),
    )
    conn.execute(
        "INSERT INTO product_plan_batch_dispatch(operation_id,session_id,next_attempt_at) VALUES(?,?,?)",
        (str(operation_id), session_id, now.timestamp()),
    )
    return Accepted(batch_id=batch_id, batch_operation_id=operation_id)


def due_dispatch(conn: Connection, now: float) -> Row | None:
    return conn.execute(
        "SELECT d.*,o.batch_id,o.actor_id,p.org_id "
        + DISPATCH_SESSIONS
        + "WHERE d.next_attempt_at<=? AND "
        + LIVE_DISPATCH_SESSION
        + "AND EXISTS(SELECT 1 FROM product_plan_batch_attempts a "
        "WHERE a.operation_id=d.operation_id AND a.state='pending') "
        "ORDER BY d.next_attempt_at,o.sequence LIMIT 1",
        (now, now),
    ).fetchone()


def claim_dispatch(conn: Connection, now: float, lease_seconds: int) -> DispatchClaim | None:
    row = due_dispatch(conn, now)
    if row is None:
        return None
    lease_until = now + lease_seconds
    claimed = conn.execute(
        "UPDATE product_plan_batch_dispatch SET next_attempt_at=?,generation=generation+1 "
        "WHERE operation_id=? AND generation=? AND next_attempt_at=?",
        (lease_until, row["operation_id"], row["generation"], row["next_attempt_at"]),
    )
    if claimed.rowcount != 1:
        return None
    return DispatchClaim(
        receipt=Accepted(batch_id=row["batch_id"], batch_operation_id=row["operation_id"]),
        actor_id=row["actor_id"],
        org_id=row["org_id"],
        session_id=row["session_id"],
        generation=row["generation"] + 1,
        failures=row["failures"],
    )


def resume_dispatch(conn: Connection, operation_id: UUID, session_id: str, now: float) -> None:
    if dispatch_scheduled(conn, str(operation_id), now):
        return
    conn.execute(
        "INSERT INTO product_plan_batch_dispatch(operation_id,session_id,next_attempt_at) "
        "SELECT ?,?,? WHERE EXISTS(SELECT 1 FROM product_plan_batch_attempts WHERE operation_id=? AND state='pending') "
        "ON CONFLICT(operation_id) DO UPDATE SET session_id=excluded.session_id,"
        "next_attempt_at=excluded.next_attempt_at,failures=0,generation=generation+1",
        (str(operation_id), session_id, now, str(operation_id)),
    )


def dispatch_scheduled(conn: Connection, operation_id: str, now: float) -> bool:
    return (
        conn.execute(
            "SELECT 1 "
            + DISPATCH_SESSIONS
            + "WHERE d.operation_id=? AND d.next_attempt_at IS NOT NULL AND "
            + LIVE_DISPATCH_SESSION,
            (operation_id, now),
        ).fetchone()
        is not None
    )


def dispatch_session_deadline(conn: Connection, claim: DispatchClaim, now: float) -> float | None:
    row = conn.execute(
        "SELECT s.expires_at "
        + DISPATCH_SESSIONS
        + "WHERE d.operation_id=? AND d.generation=? AND d.session_id=? AND o.batch_id=? "
        "AND o.actor_id=? AND p.org_id=? AND " + LIVE_DISPATCH_SESSION,
        (
            str(claim.receipt.batch_operation_id),
            claim.generation,
            claim.session_id,
            str(claim.receipt.batch_id),
            claim.actor_id,
            claim.org_id,
            now,
        ),
    ).fetchone()
    return float(row[0]) if row is not None else None


def finish_dispatch(conn: Connection, claim: DispatchClaim, next_attempt_at: float | None, failures: int) -> None:
    operation = str(claim.receipt.batch_operation_id)
    scope = (operation, claim.generation)
    removed = conn.execute(
        "DELETE FROM product_plan_batch_dispatch WHERE operation_id=? AND generation=? AND NOT EXISTS("
        "SELECT 1 FROM product_plan_batch_attempts WHERE operation_id=? AND state='pending')",
        (*scope, operation),
    )
    if removed.rowcount:
        return
    conn.execute(
        "UPDATE product_plan_batch_dispatch SET failures=?,next_attempt_at=? WHERE operation_id=? AND generation=?",
        (failures, next_attempt_at, *scope),
    )


def revision(conn: Connection, batch_id: UUID) -> None:
    conn.execute("UPDATE product_plan_batches SET revision=revision+1 WHERE batch_id=?", (str(batch_id),))


def ensure_idle(conn: Connection, row: Row, expected: int) -> None:
    if row["revision"] != expected:
        raise ProductError(409, "REVISION_CONFLICT", "批次已有新结果，请重新读取", current_revision=row["revision"])
    if conn.execute(ATTEMPTS + " WHERE o.batch_id=? AND a.state='pending' LIMIT 1", (row["batch_id"],)).fetchone():
        raise invalid_state("前一批次操作仍待执行，请先核对或继续原操作")


def last_publication(conn: Connection, batch_id: str, child_id: str) -> Row | None:
    return conn.execute(
        ATTEMPTS + " WHERE o.batch_id=? AND a.child_id=? AND o.kind<>'withdraw' ORDER BY o.sequence DESC LIMIT 1",
        (batch_id, child_id),
    ).fetchone()


def last_withdrawal(conn: Connection, batch_id: str, child_id: str) -> Row | None:
    return conn.execute(
        ATTEMPTS + " WHERE o.batch_id=? AND a.child_id=? AND o.kind='withdraw' ORDER BY o.sequence DESC LIMIT 1",
        (batch_id, child_id),
    ).fetchone()


def save_outcome(
    conn: Connection,
    batch_id: UUID,
    operation_id: UUID,
    child_id: str,
    state: str,
    *,
    error: str | None = None,
    publication: str | None = None,
    withdrawal_id: str | None = None,
) -> bool:
    changed = conn.execute(
        "UPDATE product_plan_batch_attempts SET state=?,error_code=?,publication_json=?,withdrawal_id=? "
        "WHERE operation_id=? AND child_id=? AND state='pending'",
        (state, error, publication, withdrawal_id, str(operation_id), child_id),
    )
    if changed.rowcount != 1:
        return False
    revision(conn, batch_id)
    return True


def attempt_failure_id(operation_id: UUID, child_id: str) -> UUID:
    return uuid5(operation_id, f"{ITEM_FAILED}:{child_id}")


def save_failure(conn: Connection, accepted: Accepted, child_id: str, error: str, now: datetime) -> None:
    if not conn.in_transaction:
        raise ValueError("逐人失败结果与事件必须在同一事务登记")
    op_id, batch_id = accepted.batch_operation_id, accepted.batch_id
    if not save_outcome(conn, batch_id, op_id, child_id, "failed", error=error):
        return
    code = error if error in EVENT_ERROR_CODES else "BATCH_ITEM_FAILED"
    created = conn.execute(
        ATTEMPT_FAILURE_EVENT,
        (str(attempt_failure_id(op_id, child_id)), now.timestamp(), code, str(op_id), child_id, str(batch_id)),
    )
    if created.rowcount != 1:
        raise ValueError("未能登记与批次失败回执对应的事件")


def recorded_failure_event(conn: Connection, item: Row, error: str | None) -> UUID | None:
    child_id = item["child_id"]
    identifier = item["withdrawal_id"] or str(attempt_failure_id(UUID(item["operation_id"]), child_id))
    event = conn.execute(
        "SELECT e.event_id,e.payload_json,p.org_id FROM product_outbox e "
        "JOIN product_plan_batches b ON b.batch_id=e.resource_id "
        "JOIN product_plan_batch_previews p USING(preview_hash) "
        "WHERE e.event_id=? AND e.event_type=? AND e.resource_id=? AND e.child_id=? "
        "AND e.resource_version BETWEEN 1 AND b.revision",
        (identifier, ITEM_FAILED, item["batch_id"], child_id),
    ).fetchone()
    if event is None:
        return None
    try:
        payload = BatchFailurePayload.model_validate_json(event["payload_json"])
    except ValidationError:
        return None
    expected = (
        str(payload.org_id),
        str(payload.batch_operation_id),
        str(payload.item_id),
        payload.operation_kind,
    )
    if expected != (event["org_id"], item["operation_id"], item["item_id"], item["kind"]):
        return None
    if item["withdrawal_id"]:
        expected_code = error if error in WITHDRAWAL_EVENT_ERROR_CODES else None
    else:
        expected_code = error if error in EVENT_ERROR_CODES else "BATCH_ITEM_FAILED"
    return UUID(event["event_id"]) if payload.error_code == expected_code else None
