import logging
import sqlite3
from datetime import datetime
from threading import Event
from uuid import UUID, uuid5

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.errors import ProductError
from shenban.product.notifications.report_events import SIGNED_REPORT_EVENT, report_source_exists
from shenban.product.notifications.store import DELIVERIES, FAMILY_JOINS, OPEN_CHILD, timestamp_us, transaction
from shenban.product.recovery.ledger import RecoveryError

LOG = logging.getLogger(__name__)
POLL_SECONDS = 0.5
DUE = """
AND d.state IN ('pending','failed') AND d.next_attempt_at<=? AND o.delivered_at IS NULL
ORDER BY d.next_attempt_at,d.delivery_id LIMIT 1
"""
REPORT_DUE = f"""
SELECT o.event_id,o.child_id,f.primary_guardian_id,COALESCE(r.attempts,0) AS attempts
FROM product_outbox o {FAMILY_JOINS}
LEFT JOIN product_report_notification_retries r ON r.event_id=o.event_id
WHERE {OPEN_CHILD} AND {SIGNED_REPORT_EVENT} AND o.delivered_at IS NULL AND o.occurred_at<=?
  AND (r.next_attempt_at IS NULL OR r.next_attempt_at<=?)
ORDER BY o.occurred_at,o.event_id LIMIT 1
"""


def write_guardian_notification(
    conn: sqlite3.Connection, access: ProductAccess, row: sqlite3.Row, now: datetime
) -> None:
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
    if message is None:
        raise sqlite3.IntegrityError("未完整写入站内消息")


def deliver(conn: sqlite3.Connection, access: ProductAccess, row: sqlite3.Row, now: datetime) -> None:
    write_guardian_notification(conn, access, row, now)
    child_delivery = conn.execute(
        "UPDATE product_plan_deliveries SET state='delivered',attempts=attempts+1,next_attempt_at=NULL,delivered_at=? "
        "WHERE delivery_id=?",
        (now.timestamp(), row["delivery_id"]),
    )
    outbox = conn.execute(
        "UPDATE product_outbox SET delivered_at=? WHERE event_id=?", (now.timestamp(), row["event_id"])
    )
    if child_delivery.rowcount != 1 or outbox.rowcount != 1:
        raise sqlite3.IntegrityError("未完整写入计划投递")


def next_attempt(now: datetime, attempts: int) -> float:
    return now.timestamp() + min(60, 2.0 ** min(attempts, 6))


def deliver_next_plan(access: ProductAccess) -> bool:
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
            conn.execute(
                "UPDATE product_plan_deliveries SET state='failed',attempts=attempts+1,next_attempt_at=? "
                "WHERE delivery_id=?",
                (next_attempt(now, row["attempts"]), row["delivery_id"]),
            )
        conn.execute("RELEASE plan_delivery_attempt")
    return True


def due_report(conn: sqlite3.Connection, now: datetime) -> sqlite3.Row | None:
    if not report_source_exists(conn):
        return None
    timestamp = now.timestamp()
    row: sqlite3.Row | None = conn.execute(REPORT_DUE, (timestamp, timestamp)).fetchone()
    return row


def deliver_next_report(access: ProductAccess) -> bool:
    with transaction(access.settings) as conn:
        if due_report(conn, access.clock()) is None:
            return False
    with transaction(access.settings, write=True) as conn:
        now = access.clock()
        row = due_report(conn, now)
        if row is None:
            return False
        event_id = row["event_id"]
        conn.execute("SAVEPOINT report_delivery_attempt")
        try:
            write_guardian_notification(conn, access, row, now)
            outbox = conn.execute(
                "UPDATE product_outbox SET delivered_at=? WHERE event_id=? AND delivered_at IS NULL",
                (now.timestamp(), event_id),
            )
            if outbox.rowcount != 1:
                raise sqlite3.IntegrityError("未完整写入报告送达记录")
            conn.execute("DELETE FROM product_report_notification_retries WHERE event_id=?", (event_id,))
        except (ProductError, sqlite3.IntegrityError, ValueError):
            conn.execute("ROLLBACK TO report_delivery_attempt")
            conn.execute(
                "INSERT INTO product_report_notification_retries (event_id,attempts,next_attempt_at) VALUES (?,1,?) "
                "ON CONFLICT(event_id) DO UPDATE SET attempts=attempts+1,next_attempt_at=excluded.next_attempt_at",
                (event_id, next_attempt(now, row["attempts"])),
            )
        conn.execute("RELEASE report_delivery_attempt")
    return True


def deliver_next(access: ProductAccess) -> bool:
    plan_progressed = deliver_next_plan(access)
    report_progressed = deliver_next_report(access)
    return plan_progressed or report_progressed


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
