import logging
import sqlite3
from datetime import datetime
from threading import Event
from uuid import UUID, uuid5

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.errors import ProductError
from shenban.product.notifications.store import DELIVERIES, timestamp_us, transaction
from shenban.product.recovery.ledger import RecoveryError

LOG = logging.getLogger(__name__)
POLL_SECONDS = 0.5
DUE = """
AND d.state IN ('pending','failed') AND d.next_attempt_at<=? AND o.delivered_at IS NULL
ORDER BY d.next_attempt_at,d.delivery_id LIMIT 1
"""


def deliver(conn: sqlite3.Connection, access: ProductAccess, row: sqlite3.Row, now: datetime) -> None:
    guardian = access.identities.identity(conn, row["primary_guardian_id"], now=now)
    guardian_authority(conn, access.settings, guardian, row["child_id"], guardian.user_id, now)
    notification_id = str(uuid5(UUID(row["event_id"]), guardian.user_id))
    conn.execute(
        "INSERT INTO product_notifications (created_at_us,notification_id,recipient_id,event_id) "
        "VALUES (MAX(?,COALESCE((SELECT seq+1 FROM sqlite_sequence WHERE name='product_notifications'),1)),?,?,?) "
        "ON CONFLICT(recipient_id,event_id) DO NOTHING",
        (timestamp_us(now), notification_id, guardian.user_id, row["event_id"]),
    )
    message = conn.execute(
        "SELECT 1 FROM product_notifications WHERE recipient_id=? AND event_id=?",
        (guardian.user_id, row["event_id"]),
    ).fetchone()
    child_delivery = conn.execute(
        "UPDATE product_plan_deliveries SET state='delivered',attempts=attempts+1,next_attempt_at=NULL,delivered_at=? "
        "WHERE delivery_id=?",
        (now.timestamp(), row["delivery_id"]),
    )
    outbox = conn.execute(
        "UPDATE product_outbox SET delivered_at=? WHERE event_id=?", (now.timestamp(), row["event_id"])
    )
    if message is None or child_delivery.rowcount != 1 or outbox.rowcount != 1:
        raise sqlite3.IntegrityError("未完整写入计划投递")


def deliver_next(access: ProductAccess) -> bool:
    with transaction(access.settings) as conn:
        due = conn.execute("SELECT 1 " + DELIVERIES + DUE, (access.clock().timestamp(),)).fetchone()
    if due is None:
        return False
    with transaction(access.settings, write=True) as conn:
        now = access.clock()
        row = conn.execute(
            "SELECT d.*,f.primary_guardian_id " + DELIVERIES + DUE,
            (now.timestamp(),),
        ).fetchone()
        if row is None:
            return False
        conn.execute("SAVEPOINT plan_delivery_attempt")
        try:
            deliver(conn, access, row, now)
        except (ProductError, sqlite3.IntegrityError, ValueError):
            conn.execute("ROLLBACK TO plan_delivery_attempt")
            delay = min(60, 2 ** min(row["attempts"], 6))
            conn.execute(
                "UPDATE product_plan_deliveries SET state='failed',attempts=attempts+1,next_attempt_at=? "
                "WHERE delivery_id=?",
                (now.timestamp() + delay, row["delivery_id"]),
            )
        conn.execute("RELEASE plan_delivery_attempt")
    return True


def maintain(access: ProductAccess, stop: Event) -> None:
    unavailable = False
    while not stop.is_set():
        try:
            progressed = deliver_next(access)
            unavailable = False
            if progressed:
                continue
        except (OSError, sqlite3.Error, RecoveryError) as error:
            if not unavailable:
                LOG.warning("站内投递存储暂不可用（%s）", type(error).__name__)
                unavailable = True
        stop.wait(POLL_SECONDS)
