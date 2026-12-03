import sqlite3
from base64 import b64decode, urlsafe_b64encode
from collections.abc import Iterator
from datetime import UTC, datetime
from hashlib import sha256
from itertools import islice
from typing import Self
from uuid import UUID

from pydantic import AwareDatetime, StrictBool

from shenban.product.access import ProductAccess
from shenban.product.collaboration_tasks.authority import CollaborationAuthority
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import IdentityView
from shenban.product.notifications.client_receipts import record_receipts
from shenban.product.notifications.models import (
    AcknowledgeNotifications,
    ClientReceipt,
    CollaborationNotice,
    MarkRead,
    PlanDerivedNotice,
    StaffNotice,
    StaffNoticeFields,
)
from shenban.product.notifications.plan_derived_events import PLAN_DERIVED
from shenban.product.notifications.store import EPOCH, instant_us, timestamp_us
from shenban.product.notifications.targets import (
    DeliveryUnavailable,
    collaboration_source_exists,
    plan_recipient_member,
    require_recipient,
    source_for,
)
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member

INBOX = """
SELECT o.*,n.notification_id,n.recipient_id,n.created_at_us,n.read_at_us,r.received_at_us,t.org_id
FROM product_notification_targets t JOIN product_outbox o USING(event_id)
JOIN product_notifications n ON n.event_id=t.event_id AND n.recipient_id=t.recipient_id
LEFT JOIN product_notification_client_receipts r ON r.notification_id=n.notification_id
WHERE o.event_type IN ('collaboration.assigned','plan.derived')
    AND o.delivered_at IS NOT NULL AND t.org_id=? AND t.recipient_id=?
"""


class StaffCursor(ApiModel):
    recipient_id: str
    org_id: str
    unread_only: StrictBool
    as_of: AwareDatetime
    before: AwareDatetime

    def encode(self) -> str:
        return urlsafe_b64encode(self.model_dump_json().encode()).decode()

    @classmethod
    def parse(cls, value: str, recipient: str, org: str, unread: bool) -> Self:
        try:
            result = cls.model_validate_json(b64decode(value, altchars=b"-_", validate=True))
            if (result.recipient_id, result.org_id, result.unread_only) != (recipient, org, unread):
                raise ValueError
            if not EPOCH < result.before <= result.as_of:
                raise ValueError
        except ValueError:
            raise ProductError(422, "VALIDATION_FAILED", "收件翻页位置与当前机构或账号不一致") from None
        return result


def authorized(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    org: str,
    now: datetime,
    rows: sqlite3.Cursor,
) -> Iterator[sqlite3.Row]:
    for row in rows:
        try:
            source = source_for(conn, row)
            if source.organization == org and require_recipient(conn, access, source, now) == identity.user_id:
                yield row
        except DeliveryUnavailable as error:
            if error.code == "AUTHORITY_UNAVAILABLE":
                raise ProductError(503, "SERVICE_UNAVAILABLE", "协同收件权限暂时无法核对", retryable=True) from None
        except ValueError:
            continue


def require_inbox(
    conn: sqlite3.Connection, access: ProductAccess, identity: IdentityView, org: str, now: datetime
) -> None:
    member = plan_recipient_member(identity, org, now)
    if member is not None:
        try:
            require_activation(conn, read_member(conn, org, member.membership_id, now), now)
        except ProductError as error:
            if error.status not in (403, 404):
                raise
        else:
            return
    CollaborationAuthority(access).active(conn, identity, org, write=True)
    if not collaboration_source_exists(conn):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "协同事项通知来源尚未接入", retryable=True)


def notice(row: sqlite3.Row) -> StaffNotice:
    fields = StaffNoticeFields(
        notification_id=row["notification_id"],
        recipient_id=row["recipient_id"],
        event_id=row["event_id"],
        org_id=row["org_id"],
        resource_id=row["resource_id"],
        resource_version=row["resource_version"],
        created_at=instant_us(row["created_at_us"]),
        delivered_at=datetime.fromtimestamp(row["delivered_at"], UTC),
        received_at=instant_us(row["received_at_us"]) if row["received_at_us"] is not None else None,
        read_at=instant_us(row["read_at_us"]) if row["read_at_us"] is not None else None,
    )
    if row["event_type"] == PLAN_DERIVED:
        return PlanDerivedNotice(event_type=PLAN_DERIVED, child_id=row["child_id"], **fields.model_dump())
    return CollaborationNotice(event_type=row["event_type"], **fields.model_dump())


def page(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    org: str,
    now: datetime,
    *,
    cursor: str | None,
    unread: bool,
    limit: int,
) -> tuple[tuple[StaffNotice, ...], datetime, str | None]:
    require_inbox(conn, access, identity, org, now)
    position = StaffCursor.parse(cursor, identity.user_id, org, unread) if cursor else None
    before = timestamp_us(position.before) if position else None
    rows = conn.execute(
        INBOX + " AND (? IS NULL OR n.created_at_us<?) AND (?=0 OR n.read_at_us IS NULL) ORDER BY n.created_at_us DESC",
        (org, identity.user_id, before, before, unread),
    )
    visible = tuple(islice(authorized(conn, access, identity, org, now, rows), limit + 1))
    messages = tuple(notice(row) for row in visible[:limit])
    as_of = position.as_of if position else messages[0].created_at if messages else EPOCH
    following = (
        StaffCursor(
            recipient_id=identity.user_id,
            org_id=org,
            unread_only=unread,
            as_of=as_of,
            before=messages[-1].created_at,
        ).encode()
        if len(visible) > limit
        else None
    )
    return messages, as_of, following


def checkpoint(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    org: str,
    session: str,
    now: datetime,
) -> str:
    require_inbox(conn, access, identity, org, now)
    digest = sha256(f"{session}:{org}".encode())
    rows = conn.execute(INBOX + " ORDER BY n.created_at_us DESC", (org, identity.user_id))
    for row in authorized(conn, access, identity, org, now, rows):
        digest.update(f"{row['event_id']}:{row['resource_version']}:{row['read_at_us'] or 0}\n".encode())
    return digest.hexdigest()


def acknowledge(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    org: str,
    now: datetime,
    body: AcknowledgeNotifications,
) -> tuple[ClientReceipt, ...]:
    require_inbox(conn, access, identity, org, now)
    placeholders = ",".join("?" for _ in body.entries)
    rows = conn.execute(
        INBOX + f" AND n.notification_id IN ({placeholders})",
        (org, identity.user_id, *(str(entry.notification_id) for entry in body.entries)),
    )
    return record_receipts(conn, authorized(conn, access, identity, org, now, rows), body, now)


def mark_read(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    org: str,
    now: datetime,
    body: MarkRead,
) -> int:
    require_inbox(conn, access, identity, org, now)
    where = " AND n.read_at_us IS NULL"
    if body.ids is not None:
        placeholders = ",".join("?" for _ in body.ids)
        rows = conn.execute(
            INBOX + where + f" AND n.notification_id IN ({placeholders})", (org, identity.user_id, *map(str, body.ids))
        )
    else:
        assert body.all_before is not None
        rows = conn.execute(
            INBOX + where + " AND n.created_at_us<=?", (org, identity.user_id, timestamp_us(body.all_before))
        )
    identifiers = tuple(row["notification_id"] for row in authorized(conn, access, identity, org, now, rows))
    return conn.executemany(
        "UPDATE product_notifications SET read_at_us=MAX(?,created_at_us) "
        "WHERE notification_id=? AND recipient_id=? AND read_at_us IS NULL",
        ((timestamp_us(now), identifier, identity.user_id) for identifier in identifiers),
    ).rowcount


def target(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    org: str,
    now: datetime,
    notification_id: UUID,
    event_id: UUID,
) -> StaffNotice:
    require_inbox(conn, access, identity, org, now)
    rows = conn.execute(
        INBOX + " AND n.notification_id=? AND o.event_id=? AND o.delivered_at<=?",
        (org, identity.user_id, str(notification_id), str(event_id), now.timestamp()),
    )
    row = next(authorized(conn, access, identity, org, now, rows), None)
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "当前范围内没有可查看的通知目标")
    return notice(row)
