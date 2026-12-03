from datetime import datetime
from sqlite3 import Connection, Row
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.grants.access import GrantAccess, GrantPermit
from shenban.product.organization_groups.store import group_has_child, require_group
from shenban.product.organizations.mutations.store import read_member
from shenban.product.plan_batches.models import Accepted
from shenban.product.plan_batches.results import withdrawal_receipt

BATCH_LINK = """
FROM product_plan_batch_attempts a
JOIN product_plan_batch_operations o USING(operation_id)
JOIN product_plan_batches b USING(batch_id)
JOIN product_plan_batch_previews p USING(preview_hash)
"""
SCOPE_FIELDS = ("batch_id", "operation_id", "org_id", "group_id")


def invalid_link() -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", "无法核对该计划撤回的原批次及发布版本。")


def linked_attempt(conn: Connection, withdrawal_id: str) -> Row | None:
    if (
        conn.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='product_plan_batch_attempts'").fetchone()
        is None
    ):
        return None
    rows = conn.execute(
        "SELECT a.*,o.kind,o.sequence,o.batch_id,o.actor_id,p.org_id,p.group_id,p.actor_id AS preview_actor "
        + BATCH_LINK
        + "WHERE a.withdrawal_id=? LIMIT 2",
        (withdrawal_id,),
    ).fetchall()
    if len(rows) > 1:
        raise invalid_link()
    return rows[0] if rows else None


def remember(conn: Connection, accepted: Accepted, child_id: str, withdrawal_id: str) -> None:
    linked = linked_attempt(conn, withdrawal_id)
    if linked is None or (linked["batch_id"], linked["operation_id"], linked["child_id"]) != (
        str(accepted.batch_id),
        str(accepted.batch_operation_id),
        child_id,
    ):
        raise invalid_link()
    conn.execute(
        "INSERT INTO product_plan_withdrawal_batch_scopes (withdrawal_id,batch_id,operation_id,org_id,group_id) "
        "VALUES (?,?,?,?,?)",
        (withdrawal_id, *(linked[key] for key in SCOPE_FIELDS)),
    )


def remember_queued(conn: Connection) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO product_plan_withdrawal_batch_scopes "
        "(withdrawal_id,batch_id,operation_id,org_id,group_id) "
        "SELECT w.withdrawal_id,o.batch_id,o.operation_id,p.org_id,p.group_id "
        + BATCH_LINK
        + "JOIN product_plan_withdrawals w ON w.withdrawal_id=a.withdrawal_id "
        "WHERE w.status='queued' AND a.state='withdrawal_requested' AND o.kind='withdraw' "
        "GROUP BY w.withdrawal_id HAVING count(*)=1"
    )


def require_current(conn: Connection, withdrawal: Row, permit: GrantPermit, now: datetime) -> None:
    withdrawal_id = withdrawal["withdrawal_id"]
    original = conn.execute(
        "SELECT batch_id,operation_id,org_id,group_id FROM product_plan_withdrawal_batch_scopes WHERE withdrawal_id=?",
        (withdrawal_id,),
    ).fetchone()
    current = linked_attempt(conn, withdrawal_id)
    if original is None and current is None:
        return
    if current is None or (original is not None and tuple(original) != tuple(current[key] for key in SCOPE_FIELDS)):
        raise invalid_link()
    if (
        current["kind"] != "withdraw"
        or current["state"] != "withdrawal_requested"
        or current["actor_id"] != permit.actor_id
        or current["preview_actor"] != permit.actor_id
        or current["org_id"] != permit.org_id
        or current["child_id"] != permit.child_id
    ):
        raise invalid_link()
    if withdrawal_receipt(conn, current) is None:
        raise invalid_link()
    if (group := current["group_id"]) is not None:
        org, membership = permit.org_id, permit.membership_id
        if org is None or membership is None:
            raise GrantAccess.denied()
        try:
            group_id = UUID(group)
        except (TypeError, ValueError, AttributeError):
            raise invalid_link() from None
        member = read_member(conn, org, membership, now).view
        require_group(conn, member, group_id)
        if not group_has_child(conn, org, group_id, permit.child_id):
            raise GrantAccess.denied()
