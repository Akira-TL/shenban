import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime

from shenban.product.errors import ProductError
from shenban.product.notifications.models import AcknowledgeNotifications, ClientReceipt
from shenban.product.notifications.store import instant_us, timestamp_us


def record_receipts(
    conn: sqlite3.Connection,
    rows: Iterable[sqlite3.Row],
    body: AcknowledgeNotifications,
    now: datetime,
) -> tuple[ClientReceipt, ...]:
    indexed = {row["notification_id"]: row for row in rows}
    resolved: list[sqlite3.Row] = []
    for entry in body.entries:
        row = indexed.get(str(entry.notification_id))
        if row is None or row["event_id"] != str(entry.event_id):
            raise ProductError(404, "RESOURCE_NOT_FOUND", "当前范围内没有该消息或事件")
        resolved.append(row)
    result: list[ClientReceipt] = []
    for row in resolved:
        delivered = datetime.fromtimestamp(row["delivered_at"], UTC)
        observed = max(timestamp_us(now), timestamp_us(delivered), row["created_at_us"])
        stored = conn.execute(
            "INSERT INTO product_notification_client_receipts VALUES (?,?) "
            "ON CONFLICT(notification_id) DO NOTHING RETURNING received_at_us",
            (row["notification_id"], observed),
        ).fetchone()
        if stored is None:
            stored = conn.execute(
                "SELECT received_at_us FROM product_notification_client_receipts WHERE notification_id=?",
                (row["notification_id"],),
            ).fetchone()
        if stored is None:
            raise sqlite3.IntegrityError("客户端收件回执未完整写入")
        result.append(
            ClientReceipt(
                notification_id=row["notification_id"],
                event_id=row["event_id"],
                delivered_at=delivered,
                received_at=instant_us(stored[0]),
                read_at=instant_us(row["read_at_us"]) if row["read_at_us"] is not None else None,
            )
        )
    return tuple(result)
