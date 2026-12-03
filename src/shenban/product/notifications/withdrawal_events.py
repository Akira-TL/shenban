import sqlite3
from datetime import datetime
from uuid import UUID, uuid5

from shenban.product.errors import ApiModel
from shenban.product.notifications.staging import pin_guardian_event

PLAN_WITHDRAWN = "plan.withdrawn"
WITHDRAWAL_SOURCE = """
FROM product_plan_withdrawals w JOIN product_plan_versions v USING(plan_version_id)
WHERE w.status='succeeded' AND v.status<>'draft' AND v.version>=1
"""
WITHDRAWN_EVENT_MATCH = f"""
o.event_type='{PLAN_WITHDRAWN}' AND EXISTS (
    SELECT 1 {WITHDRAWAL_SOURCE}
    AND w.plan_version_id=o.resource_id AND v.child_id=o.child_id AND v.version=o.resource_version
    AND w.finished_at=o.occurred_at
    AND w.withdrawal_id=json_extract(CASE WHEN json_valid(o.payload_json) THEN o.payload_json ELSE '{{}}' END,
        '$.withdrawalId')
)
"""


class PlanWithdrawnEvent(ApiModel):
    withdrawal_id: UUID


def withdrawal_source_exists(conn: sqlite3.Connection) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_plan_withdrawals'"
        ).fetchone()
        is not None
    )


def withdrawal_source(conn: sqlite3.Connection, withdrawal_id: UUID) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT w.plan_version_id,w.finished_at,w.permit_json,v.child_id,v.version "
        + WITHDRAWAL_SOURCE
        + " AND w.withdrawal_id=?",
        (str(withdrawal_id),),
    ).fetchone()


def withdrawal_event_id(plan_version_id: UUID) -> UUID:
    return uuid5(plan_version_id, PLAN_WITHDRAWN)


def stage_withdrawal_event(conn: sqlite3.Connection, withdrawal_id: UUID, now: datetime) -> None:
    if not conn.in_transaction:
        raise ValueError("撤回通知必须写入业务事务")
    source = withdrawal_source(conn, withdrawal_id)
    if source is None or source["finished_at"] != now.timestamp():
        raise ValueError("撤回通知必须引用本次成功回执")
    event_id = withdrawal_event_id(UUID(source["plan_version_id"]))
    payload = PlanWithdrawnEvent(withdrawal_id=withdrawal_id).model_dump_json(by_alias=True)
    identifiers = (str(event_id), PLAN_WITHDRAWN, source["plan_version_id"], source["child_id"], source["version"])
    created = conn.execute(
        "INSERT INTO product_outbox "
        "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
        "VALUES (?,?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING",
        (*identifiers, source["finished_at"], payload),
    )
    if created.rowcount == 1:
        pin_guardian_event(conn, event_id)
        return
    existing = conn.execute(
        "SELECT 1 FROM product_outbox WHERE event_id=? AND event_type=? AND resource_id=? AND child_id=? "
        "AND resource_version=? AND occurred_at=? AND payload_json=?",
        (*identifiers, source["finished_at"], payload),
    ).fetchone()
    if existing is None:
        raise ValueError("已登记撤回事件与原回执不一致")
