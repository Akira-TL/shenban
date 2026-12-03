import json
from datetime import UTC, datetime
from sqlite3 import Connection, Row
from uuid import UUID, uuid4

from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.store import secret_digest
from shenban.product.plan_batches.models import Accepted, BatchSummary, FrozenTarget, OperationKind
from shenban.product.plans.models import PlanVersion
from shenban.product.plans.store import stored_version

BATCHES = (
    "SELECT b.*,p.actor_id,p.org_id,p.group_id,p.template_json,p.template_version_id,p.effective_at "
    "FROM product_plan_batches b JOIN product_plan_batch_previews p USING(preview_hash)"
)
ATTEMPTS = (
    "SELECT a.*,o.kind,o.sequence FROM product_plan_batch_attempts a "
    "JOIN product_plan_batch_operations o USING(operation_id)"
)
LATEST = " WHERE o.batch_id=? ORDER BY o.sequence DESC,a.child_id"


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


def operation(conn: Connection, operation_id: UUID, batch_id: UUID) -> Row:
    row = conn.execute(
        "SELECT * FROM product_plan_batch_operations WHERE operation_id=? AND batch_id=?",
        (str(operation_id), str(batch_id)),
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
) -> Accepted:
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
    return Accepted(batch_id=batch_id, batch_operation_id=operation_id)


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
) -> None:
    changed = conn.execute(
        "UPDATE product_plan_batch_attempts SET state=?,error_code=?,publication_json=?,withdrawal_id=? "
        "WHERE operation_id=? AND child_id=? AND state='pending'",
        (state, error, publication, withdrawal_id, str(operation_id), child_id),
    )
    if changed.rowcount:
        revision(conn, batch_id)
