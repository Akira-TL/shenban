import logging
import sqlite3
from datetime import datetime
from threading import Event
from uuid import UUID, uuid5

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.notifications.plan_derived_events import PLAN_DERIVED
from shenban.product.notifications.report_events import REPORT_SIGNED
from shenban.product.notifications.staging import PLAN_PUBLISHED
from shenban.product.notifications.store import timestamp_us, transaction
from shenban.product.notifications.targets import (
    ASSIGNED,
    DeliveryUnavailable,
    EventType,
    require_recipient,
    source_for,
)
from shenban.product.notifications.withdrawal_events import PLAN_WITHDRAWN
from shenban.product.recovery.ledger import RecoveryError

LOG = logging.getLogger(__name__)
POLL_SECONDS = 0.5
MAX_ATTEMPTS = 5
DUE = """
SELECT o.*,d.delivery_id,MAX(COALESCE(d.attempts,0),COALESCE(r.attempts,0),COALESCE(f.attempts,0)) AS attempts,
       COALESCE(f.cycle_attempts,d.attempts,r.attempts,0) AS cycle_attempts
FROM product_outbox o
LEFT JOIN product_plan_deliveries d ON d.event_id=o.event_id AND o.event_type='plan.published'
LEFT JOIN product_report_notification_retries r ON r.event_id=o.event_id AND o.event_type='report.signed'
LEFT JOIN product_notification_failures f ON f.event_id=o.event_id
WHERE o.event_type=? AND o.delivered_at IS NULL AND o.occurred_at<=? AND f.dead_at IS NULL
  AND COALESCE(f.next_attempt_at,d.next_attempt_at,r.next_attempt_at,o.occurred_at)<=?
ORDER BY COALESCE(f.next_attempt_at,d.next_attempt_at,r.next_attempt_at,o.occurred_at),o.event_id
LIMIT 1
"""


def write_notification(conn: sqlite3.Connection, event_id: str, recipient: str, now: datetime) -> None:
    notification_id = str(uuid5(UUID(event_id), recipient))
    conn.execute(
        "INSERT INTO product_notifications (created_at_us,notification_id,recipient_id,event_id) "
        "VALUES (MAX(?,COALESCE((SELECT seq+1 FROM sqlite_sequence WHERE name='product_notifications'),1)),?,?,?) "
        "ON CONFLICT(recipient_id,event_id) DO NOTHING",
        (timestamp_us(now), notification_id, recipient, event_id),
    )
    row = conn.execute(
        "SELECT notification_id FROM product_notifications WHERE recipient_id=? AND event_id=?",
        (recipient, event_id),
    ).fetchone()
    if row is None:
        raise sqlite3.IntegrityError("未完整写入站内消息")


def deliver(conn: sqlite3.Connection, access: ProductAccess, row: sqlite3.Row, now: datetime) -> None:
    source = source_for(conn, row)
    recipient = require_recipient(conn, access, source, now)
    now = access.clock()
    event_id = str(source.event_id)
    write_notification(conn, event_id, recipient, now)
    if source.event_type == PLAN_PUBLISHED:
        changed = conn.execute(
            "UPDATE product_plan_deliveries SET state='delivered',attempts=attempts+1,"
            "next_attempt_at=NULL,delivered_at=? "
            "WHERE delivery_id=? AND event_id=? AND state IN ('pending','failed')",
            (now.timestamp(), row["delivery_id"], event_id),
        )
        if changed.rowcount != 1:
            raise sqlite3.IntegrityError("未完整写入计划投递")
    elif source.event_type == REPORT_SIGNED:
        conn.execute("DELETE FROM product_report_notification_retries WHERE event_id=?", (event_id,))
    outbox = conn.execute(
        "UPDATE product_outbox SET delivered_at=? WHERE event_id=? AND delivered_at IS NULL",
        (now.timestamp(), event_id),
    )
    if outbox.rowcount != 1:
        raise sqlite3.IntegrityError("未完整写入通知送达记录")


def next_attempt(now: datetime, attempts: int) -> float:
    return now.timestamp() + min(60, 2.0 ** min(attempts, 6))


def record_failure(conn: sqlite3.Connection, row: sqlite3.Row, failure: DeliveryUnavailable, now: datetime) -> None:
    attempted = row["attempts"] + 1
    consecutive = row["cycle_attempts"] + 1
    next_at = next_attempt(now, consecutive - 1)
    dead_at = now.timestamp() if failure.terminal or consecutive >= MAX_ATTEMPTS else None
    event_id, kind = row["event_id"], row["event_type"]
    conn.execute(
        "INSERT INTO product_notification_failures "
        "(event_id,attempts,cycle_attempts,reason_code,last_failed_at,next_attempt_at,dead_at,revision) "
        "VALUES (?,?,?,?,?,?,?,1) ON CONFLICT(event_id) DO UPDATE SET attempts=excluded.attempts,"
        "cycle_attempts=excluded.cycle_attempts,reason_code=excluded.reason_code,"
        "last_failed_at=excluded.last_failed_at,"
        "next_attempt_at=excluded.next_attempt_at,dead_at=excluded.dead_at,revision=revision+1",
        (event_id, attempted, consecutive, failure.code, now.timestamp(), next_at, dead_at),
    )
    if kind == PLAN_PUBLISHED and row["delivery_id"] is not None:
        conn.execute(
            "UPDATE product_plan_deliveries SET state='failed',attempts=?,next_attempt_at=? "
            "WHERE delivery_id=? AND event_id=? AND state IN ('pending','failed')",
            (attempted, next_at, row["delivery_id"], event_id),
        )
    elif kind == REPORT_SIGNED:
        conn.execute(
            "INSERT INTO product_report_notification_retries (event_id,attempts,next_attempt_at) VALUES (?,?,?) "
            "ON CONFLICT(event_id) DO UPDATE SET attempts=excluded.attempts,next_attempt_at=excluded.next_attempt_at",
            (event_id, attempted, next_at),
        )


def due(conn: sqlite3.Connection, kind: EventType, now: datetime) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(DUE, (kind, now.timestamp(), now.timestamp())).fetchone()
    return row


def deliver_kind(access: ProductAccess, kind: EventType) -> bool:
    with transaction(access.settings) as conn:
        if due(conn, kind, access.clock()) is None:
            return False
    with transaction(access.settings, write=True) as conn:
        now = access.clock()
        row = due(conn, kind, now)
        if row is None:
            return False
        conn.execute("SAVEPOINT notification_delivery")
        failure: DeliveryUnavailable | None = None
        try:
            deliver(conn, access, row, now)
        except DeliveryUnavailable as error:
            failure = error
        except ValueError:
            failure = DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
        except sqlite3.IntegrityError:
            failure = DeliveryUnavailable("DELIVERY_WRITE_FAILED")
        except ProductError:
            failure = DeliveryUnavailable("AUTHORITY_UNAVAILABLE")
        if failure is not None:
            conn.execute("ROLLBACK TO notification_delivery")
            record_failure(conn, row, failure, access.clock())
        conn.execute("RELEASE notification_delivery")
    return True


def deliver_next_plan(access: ProductAccess) -> bool:
    return deliver_kind(access, PLAN_PUBLISHED)


def deliver_next_report(access: ProductAccess) -> bool:
    return deliver_kind(access, REPORT_SIGNED)


def deliver_next_collaboration(access: ProductAccess) -> bool:
    return deliver_kind(access, ASSIGNED)


def deliver_next(access: ProductAccess) -> bool:
    plan = deliver_next_plan(access)
    withdrawal = deliver_kind(access, PLAN_WITHDRAWN)
    report = deliver_next_report(access)
    collaboration = deliver_next_collaboration(access)
    derived = deliver_kind(access, PLAN_DERIVED)
    return plan or withdrawal or report or collaboration or derived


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
