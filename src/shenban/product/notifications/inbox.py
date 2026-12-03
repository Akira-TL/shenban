import sqlite3
from base64 import b64decode, urlsafe_b64encode
from collections.abc import Iterator
from datetime import datetime
from hashlib import sha256
from itertools import islice
from typing import Self

from pydantic import AwareDatetime, StrictBool

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import ActivityAuthority, guardian_authority
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import IdentityView
from shenban.product.notifications.client_receipts import record_receipts
from shenban.product.notifications.models import AcknowledgeNotifications, ClientReceipt, MarkRead, Notification
from shenban.product.notifications.report_events import SIGNED_REPORT_EVENT, report_source_exists
from shenban.product.notifications.store import (
    EPOCH,
    FAMILY_JOINS,
    OPEN_CHILD,
    OPEN_PLAN,
    PLAN_EVENT_MATCH,
    PLAN_VERSION_JOIN,
    instant_us,
    timestamp_us,
)
from shenban.product.notifications.withdrawal_events import WITHDRAWN_EVENT_MATCH, withdrawal_source_exists

INBOX = f"""
SELECT n.notification_id,n.recipient_id,n.created_at_us,n.read_at_us,
    o.event_id,o.event_type,o.child_id,o.resource_id,o.resource_version,o.delivered_at,
    t.recipient_id AS bound_recipient,t.relationship_id AS bound_relationship,t.consent_id AS bound_consent
FROM product_notifications n JOIN product_outbox o ON o.event_id=n.event_id
LEFT JOIN product_notification_targets t ON t.event_id=o.event_id
{FAMILY_JOINS}
WHERE {OPEN_CHILD}
    AND n.recipient_id=? AND f.primary_guardian_id=n.recipient_id AND o.delivered_at IS NOT NULL
"""
PLAN_INBOX_EVENT = f"""
EXISTS (SELECT 1 FROM product_plan_deliveries d {PLAN_VERSION_JOIN}
    WHERE {PLAN_EVENT_MATCH} AND {OPEN_PLAN}
    AND d.state IN ('delivered','acknowledged') AND d.delivered_at=o.delivered_at)
"""


class InboxCursor(ApiModel):
    recipient_id: str
    unread_only: StrictBool
    as_of: AwareDatetime
    before: AwareDatetime

    def encode(self) -> str:
        return urlsafe_b64encode(self.model_dump_json().encode()).decode()

    @classmethod
    def parse(cls, value: str, identity: IdentityView, unread_only: bool) -> Self:
        try:
            cursor = cls.model_validate_json(b64decode(value, altchars=b"-_", validate=True))
            if (
                cursor.recipient_id != identity.user_id
                or cursor.unread_only != unread_only
                or not EPOCH < cursor.before <= cursor.as_of
            ):
                raise ValueError
        except ValueError:
            raise ProductError(422, "VALIDATION_FAILED", "消息分页游标已失效，请重新打开列表") from None
        return cursor


def inbox_query(conn: sqlite3.Connection) -> str:
    events = PLAN_INBOX_EVENT
    if report_source_exists(conn):
        events = f"{events} OR ({SIGNED_REPORT_EVENT})"
    if withdrawal_source_exists(conn):
        events = f"{events} OR (t.event_id IS NOT NULL AND ({WITHDRAWN_EVENT_MATCH}))"
    return f"{INBOX} AND ({events})"


def authorized_rows(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    now: datetime,
    rows: sqlite3.Cursor,
) -> Iterator[sqlite3.Row]:
    allowed: dict[str, ActivityAuthority] = {}
    denied: set[str] = set()
    for row in rows:
        child_id = row["child_id"]
        if child_id in denied:
            continue
        if child_id not in allowed:
            try:
                allowed[child_id] = guardian_authority(conn, access.settings, identity, child_id, identity.user_id, now)
            except ProductError as error:
                if error.status not in (401, 403, 404):
                    raise
                denied.add(child_id)
                continue
        current = allowed[child_id]
        if row["bound_recipient"] is not None and (
            row["bound_recipient"],
            row["bound_relationship"],
            row["bound_consent"],
        ) != (
            identity.user_id,
            current.relationship_id,
            current.consent_id,
        ):
            continue
        yield row


def notification(row: sqlite3.Row) -> Notification:
    read_at = row["read_at_us"]
    return Notification(
        notification_id=row["notification_id"],
        recipient_id=row["recipient_id"],
        event_id=row["event_id"],
        event_type=row["event_type"],
        child_id=row["child_id"],
        resource_id=row["resource_id"],
        resource_version=row["resource_version"],
        read_at=instant_us(read_at) if read_at is not None else None,
        created_at=instant_us(row["created_at_us"]),
    )


def inbox_checkpoint(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    session_id: str,
    now: datetime,
) -> str:
    digest = sha256(session_id.encode())
    rows = conn.execute(inbox_query(conn) + " ORDER BY n.created_at_us DESC", (identity.user_id,))
    for row in authorized_rows(conn, access, identity, now, rows):
        timestamp = row["read_at_us"] or 0
        digest.update(f"{row['event_id']}:{row['resource_version']}:{timestamp}\n".encode())
    return digest.hexdigest()


def page(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    now: datetime,
    *,
    cursor: str | None,
    unread_only: bool,
    limit: int,
) -> tuple[tuple[Notification, ...], datetime, str | None]:
    position = InboxCursor.parse(cursor, identity, unread_only) if cursor is not None else None
    before = timestamp_us(position.before) if position is not None else None
    rows = conn.execute(
        inbox_query(conn) + " AND (? IS NULL OR n.created_at_us<?) AND (?=0 OR n.read_at_us IS NULL) "
        "ORDER BY n.created_at_us DESC",
        (identity.user_id, before, before, unread_only),
    )
    visible = tuple(islice(authorized_rows(conn, access, identity, now, rows), limit + 1))
    messages = tuple(notification(row) for row in visible[:limit])
    as_of = messages[0].created_at if messages else EPOCH
    if position is not None:
        as_of = position.as_of
    following = None
    if len(visible) > limit:
        following = InboxCursor(
            recipient_id=identity.user_id,
            unread_only=unread_only,
            as_of=as_of,
            before=messages[-1].created_at,
        ).encode()
    return messages, as_of, following


def mark_read(
    conn: sqlite3.Connection, access: ProductAccess, identity: IdentityView, now: datetime, body: MarkRead
) -> int:
    query = inbox_query(conn) + " AND n.read_at_us IS NULL"
    if body.ids is not None:
        slots = ",".join("?" for _ in body.ids)
        rows = conn.execute(query + f" AND n.notification_id IN ({slots})", (identity.user_id, *map(str, body.ids)))
    else:
        assert body.all_before is not None
        rows = conn.execute(query + " AND n.created_at_us<=?", (identity.user_id, timestamp_us(body.all_before)))
    read_at = timestamp_us(now)
    identifiers = tuple(row["notification_id"] for row in authorized_rows(conn, access, identity, now, rows))
    return conn.executemany(
        "UPDATE product_notifications SET read_at_us=MAX(?,created_at_us) "
        "WHERE recipient_id=? AND notification_id=? AND read_at_us IS NULL",
        ((read_at, identity.user_id, identifier) for identifier in identifiers),
    ).rowcount


def acknowledge(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    now: datetime,
    body: AcknowledgeNotifications,
) -> tuple[ClientReceipt, ...]:
    placeholders = ",".join("?" for _ in body.entries)
    rows = conn.execute(
        inbox_query(conn) + f" AND n.notification_id IN ({placeholders})",
        (identity.user_id, *(str(entry.notification_id) for entry in body.entries)),
    )
    return record_receipts(conn, authorized_rows(conn, access, identity, now, rows), body, now)


def notification_target(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    now: datetime,
    notification_id: UUID,
    event_id: UUID,
) -> Notification:
    rows = conn.execute(
        inbox_query(conn) + " AND n.notification_id=? AND o.event_id=? AND o.delivered_at<=?",
        (identity.user_id, str(notification_id), str(event_id), now.timestamp()),
    )
    visible = next(authorized_rows(conn, access, identity, now, rows), None)
    if visible is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "当前消息或关联内容无法访问")
    return notification(visible)
