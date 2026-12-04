import sqlite3
from base64 import b64decode, urlsafe_b64encode
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Self
from uuid import UUID, uuid4

from pydantic import AwareDatetime

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.collaboration_tasks.authority import CollaborationAuthority
from shenban.product.errors import ApiModel, ProductError
from shenban.product.grants.access import ChildResource
from shenban.product.identity.models import IdentityView, MembershipView, Role
from shenban.product.identity.store import secret_digest
from shenban.product.notifications.models import DeadLetter, ReplayDelivery, ReplayReceipt, ReplayStatus
from shenban.product.notifications.report_events import REPORT_SIGNED
from shenban.product.notifications.staging import PLAN_PUBLISHED
from shenban.product.notifications.targets import (
    ASSIGNED,
    STAFF_EVENTS,
    DeliveryUnavailable,
    Source,
    require_recipient,
    source_for,
)
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member

INSPECT = "notifications.dead_letters.read"
REPLAY = "notifications.dead_letters.retry"
ROWS = """
SELECT o.*, f.attempts,f.reason_code,f.last_failed_at,f.dead_at,f.revision,f.cycle_attempts,t.recipient_id
FROM product_notification_failures f JOIN product_outbox o USING(event_id)
JOIN product_notification_targets t USING(event_id)
"""
UNREADABLE = (401, 403, 404, 409, 410)


class DeadCursor(ApiModel):
    actor_id: str
    org_id: str | None
    dead_at: AwareDatetime
    event_id: UUID

    def encode(self) -> str:
        return urlsafe_b64encode(self.model_dump_json().encode()).decode()

    @classmethod
    def parse(cls, value: str, actor: str, org: str | None) -> Self:
        try:
            result = cls.model_validate_json(b64decode(value, altchars=b"-_", validate=True))
            if (result.actor_id, result.org_id) != (actor, org):
                raise ValueError
        except ValueError:
            raise ProductError(422, "VALIDATION_FAILED", "投递列表位置与当前范围不一致") from None
        return result


@dataclass(frozen=True)
class Operator:
    identity: IdentityView
    membership: MembershipView | None

    @property
    def org_id(self) -> str | None:
        return self.membership.org_id if self.membership else None


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "当前范围内没有可操作的死信事件")


def operator(
    conn: sqlite3.Connection,
    identity: IdentityView,
    org: str | None,
    now: datetime,
    *,
    replay: bool = False,
) -> Operator:
    if Role.CHILD not in identity.roles:
        if org is None and Role.GUARDIAN in identity.roles:
            return Operator(identity, None)
        if org is not None:
            required = {INSPECT, REPLAY} if replay else {INSPECT}
            member = next(
                (
                    item
                    for item in identity.memberships
                    if item.org_id == org
                    and item.status == "active"
                    and item.expires_at > now
                    and required.issubset(item.actions)
                ),
                None,
            )
            if member is not None:
                stored = read_member(conn, org, member.membership_id, now)
                require_activation(conn, stored, now)
                if (stored.data_origin == "synthetic") == (identity.identity_provider == "local_research"):
                    return Operator(identity, member)
    raise ProductError(403, "GRANT_DENIED", "当前身份没有该范围的投递处置权限")


def authorized_source(
    conn: sqlite3.Connection,
    access: ProductAccess,
    acting: Operator,
    row: sqlite3.Row,
    now: datetime,
) -> Source:
    try:
        source = source_for(conn, row)
    except (DeliveryUnavailable, ValueError):
        raise missing() from None
    identity = acting.identity
    member = acting.membership
    if member is None:
        if source.event_type in STAFF_EVENTS or row["recipient_id"] != identity.user_id:
            raise missing()
        guardian_authority(conn, access.settings, identity, source.child_id, identity.user_id, now)
        return source
    if member.org_id != source.organization:
        raise missing()
    authority = CollaborationAuthority(access)
    if source.event_type == ASSIGNED:
        selected = authority.active(conn, identity, member.org_id)
        if not authority.child_access(conn, identity, selected, source.child_id, source.data_origin):
            raise missing()
    else:
        scope = "report.read" if source.event_type == REPORT_SIGNED else "plan.read"
        resource = ChildResource(str(source.resource_id), source.child_id, source.data_origin, True)
        authority.grants.for_identity(
            conn,
            identity,
            resource,
            scope,
            "service",
            member.org_id,
            organization_only=True,
        )
    return source


def dead_letters(
    conn: sqlite3.Connection,
    access: ProductAccess,
    acting: Operator,
    now: datetime,
    cursor: str | None,
    limit: int,
) -> tuple[tuple[DeadLetter, ...], str | None]:
    position = DeadCursor.parse(cursor, acting.identity.user_id, acting.org_id) if cursor else None
    before = position.dead_at.timestamp() if position else None
    rows = conn.execute(
        ROWS + " WHERE f.dead_at IS NOT NULL AND o.delivered_at IS NULL "
        "AND (? IS NOT NULL OR t.recipient_id=?) "
        "AND (? IS NULL OR (f.dead_at,f.event_id)<(?,?)) ORDER BY f.dead_at DESC,f.event_id DESC",
        (acting.org_id, acting.identity.user_id, before, before, str(position.event_id) if position else None),
    )
    result: list[DeadLetter] = []
    for row in rows:
        try:
            source = authorized_source(conn, access, acting, row, now)
        except ProductError as error:
            if error.status not in UNREADABLE:
                raise
            continue
        result.append(
            DeadLetter(
                event_id=source.event_id,
                event_type=source.event_type,
                resource_id=source.resource_id,
                resource_version=source.resource_version,
                reason_code=row["reason_code"],
                attempts=row["attempts"],
                dead_at=datetime.fromtimestamp(row["dead_at"], UTC),
                last_failed_at=datetime.fromtimestamp(row["last_failed_at"], UTC),
                revision=row["revision"],
            )
        )
        if len(result) > limit:
            following = result[-2]
            marker = DeadCursor(
                actor_id=acting.identity.user_id,
                org_id=acting.org_id,
                dead_at=following.dead_at,
                event_id=following.event_id,
            )
            return tuple(result[:-1]), marker.encode()
    return tuple(result), None


def queue_replay(
    conn: sqlite3.Connection,
    access: ProductAccess,
    acting: Operator,
    identifier: UUID,
    body: ReplayDelivery,
    operation: UUID,
    request_id: str,
    now: datetime,
) -> ReplayReceipt:
    row = conn.execute(ROWS + " WHERE o.event_id=?", (str(identifier),)).fetchone()
    if row is None:
        raise missing()
    source = authorized_source(conn, access, acting, row, now)
    actor = acting.identity.user_id
    digest = secret_digest(f"{identifier}:{acting.org_id}:{body.expected_revision}")
    previous = conn.execute(
        "SELECT event_id,request_digest,queued_at,revision FROM product_notification_replays "
        "WHERE actor_id=? AND operation_id=?",
        (actor, str(operation)),
    ).fetchone()
    if previous is not None:
        if (previous["event_id"], previous["request_digest"]) != (str(identifier), digest):
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作编号已用于不同的投递处置")
        return ReplayReceipt(
            event_id=identifier,
            queued_at=datetime.fromtimestamp(previous["queued_at"], UTC),
            revision=previous["revision"],
        )
    if row["delivered_at"] is not None or row["dead_at"] is None:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "只有尚未送达且已终止自动重试的事件可以重新排队")
    if row["revision"] != body.expected_revision:
        raise ProductError(409, "REVISION_CONFLICT", "投递状态已变化，请刷新后重试", current_revision=row["revision"])
    try:
        require_recipient(conn, access, source, now)
    except DeliveryUnavailable as error:
        if error.code == "AUTHORITY_UNAVAILABLE":
            raise ProductError(503, "SERVICE_UNAVAILABLE", "原收件人的当前授权暂无法核对", retryable=True) from None
        raise ProductError(409, "DELIVERY_TARGET_INVALID", "原收件人或事件已不具备投递条件") from None
    queued, revision = access.clock(), row["revision"] + 1
    changed = conn.execute(
        "UPDATE product_notification_failures SET dead_at=NULL,cycle_attempts=0,next_attempt_at=?,revision=? "
        "WHERE event_id=? AND revision=? AND dead_at IS NOT NULL",
        (queued.timestamp(), revision, str(identifier), body.expected_revision),
    )
    if changed.rowcount != 1:
        raise ProductError(409, "REVISION_CONFLICT", "投递状态已变化，请刷新后重试")
    if source.event_type == PLAN_PUBLISHED:
        conn.execute(
            "UPDATE product_plan_deliveries SET next_attempt_at=? WHERE event_id=? AND state='failed'",
            (queued.timestamp(), str(identifier)),
        )
    if source.event_type == REPORT_SIGNED:
        conn.execute(
            "UPDATE product_report_notification_retries SET next_attempt_at=? WHERE event_id=?",
            (queued.timestamp(), str(identifier)),
        )
    conn.execute(
        "INSERT INTO product_notification_replays VALUES (?,?,?,?,?,?)",
        (actor, str(operation), str(identifier), digest, queued.timestamp(), revision),
    )
    conn.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) VALUES (?,?,?,?,'notification_delivery',?,"
        "'notification.replay_queued',?,'service',?,?,'success')",
        (
            str(uuid4()),
            actor,
            acting.org_id,
            source.child_id,
            str(identifier),
            AuditDiff(fields=("replayQueuedAt",), revision=revision).model_dump_json(by_alias=True),
            request_id,
            queued.timestamp(),
        ),
    )
    return ReplayReceipt(event_id=identifier, queued_at=queued, revision=revision)


def read_replay(
    conn: sqlite3.Connection,
    access: ProductAccess,
    acting: Operator,
    identifier: UUID,
    operation: UUID,
    now: datetime,
) -> ReplayStatus:
    event_id = str(identifier)
    previous = conn.execute(
        "SELECT request_digest,queued_at,revision FROM product_notification_replays "
        "WHERE actor_id=? AND operation_id=? AND event_id=?",
        (acting.identity.user_id, str(operation), event_id),
    ).fetchone()
    if previous is None or previous["request_digest"] != secret_digest(
        f"{identifier}:{acting.org_id}:{previous['revision'] - 1}"
    ):
        raise missing()
    row = conn.execute(ROWS + " WHERE o.event_id=?", (event_id,)).fetchone()
    if row is None:
        raise missing()
    authorized_source(conn, access, acting, row, now)
    latest = conn.execute(
        "SELECT max(revision) FROM product_notification_replays WHERE event_id=?", (event_id,)
    ).fetchone()[0]
    if not 2 <= previous["revision"] <= latest <= row["revision"]:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "暂时无法核对重发回执与当前投递修订")
    delivered_at = None
    state: Literal["queued", "retrying", "dead", "delivered"] = "queued"
    if row["delivered_at"] is not None:
        if (
            conn.execute(
                "SELECT 1 FROM product_notifications WHERE event_id=? AND recipient_id=?",
                (event_id, row["recipient_id"]),
            ).fetchone()
            is None
        ):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "暂时无法核对原收件人的站内送达记录")
        delivered_at = datetime.fromtimestamp(row["delivered_at"], UTC)
        state = "delivered"
    elif row["dead_at"] is not None:
        state = "dead"
    elif row["cycle_attempts"]:
        state = "retrying"
    return ReplayStatus(
        event_id=identifier,
        operation_id=operation,
        queued_at=datetime.fromtimestamp(previous["queued_at"], UTC),
        revision=previous["revision"],
        delivery_revision=row["revision"],
        delivery_state=state,
        delivered_at=delivered_at,
        later_replayed=latest > previous["revision"],
    )
