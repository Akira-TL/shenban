import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid5

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.collaboration_tasks.authority import DATA_SCOPES, CollaborationAuthority
from shenban.product.collaboration_tasks.models import AssignedEvent
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess, GrantPermit
from shenban.product.grants.models import DataOrigin, GrantScope
from shenban.product.identity.models import IdentityView, MembershipView, Role
from shenban.product.notifications.plan_derived_events import PLAN_DERIVED, PlanDerivedEvent, derived_publication
from shenban.product.notifications.report_events import REPORT_SIGNED, report_event_id, report_source_exists
from shenban.product.notifications.staging import PLAN_PUBLISHED, PlanPublishedEvent
from shenban.product.notifications.withdrawal_events import (
    PLAN_WITHDRAWN,
    PlanWithdrawnEvent,
    withdrawal_event_id,
    withdrawal_source,
    withdrawal_source_exists,
)

ASSIGNED = "collaboration.assigned"
STAFF_EVENTS = (ASSIGNED, PLAN_DERIVED)
PLAN_SCOPES: tuple[GrantScope, ...] = ("plan.write", "plan.read")
EventType = Literal["plan.published", "plan.withdrawn", "plan.derived", "report.signed", "collaboration.assigned"]
FailureCode = Literal[
    "SOURCE_MISMATCH",
    "TARGET_UNVERIFIED",
    "TARGET_SUPERSEDED",
    "RECIPIENT_DENIED",
    "AUTHORITY_UNAVAILABLE",
    "DELIVERY_WRITE_FAILED",
]


class DeliveryUnavailable(Exception):
    def __init__(self, code: FailureCode, *, terminal: bool = False) -> None:
        super().__init__(code)
        self.code, self.terminal = code, terminal


@dataclass(frozen=True)
class Source:
    event_id: UUID
    event_type: EventType
    resource_id: UUID
    resource_version: int
    child_id: str
    organization: str | None
    data_origin: DataOrigin
    owner_id: str | None = None


def source_for(conn: sqlite3.Connection, event: sqlite3.Row) -> Source:
    identifier, resource = UUID(event["event_id"]), UUID(event["resource_id"])
    version, kind = event["resource_version"], event["event_type"]
    if type(version) is not int or version < 1:
        raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
    child = conn.execute(
        "SELECT data_origin FROM product_children c WHERE c.child_id=? AND c.status='active' "
        "AND NOT EXISTS (SELECT 1 FROM product_data_deletion_children d WHERE d.child_id=c.child_id)",
        (event["child_id"],),
    ).fetchone()
    if child is None:
        raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
    child_id, origin = event["child_id"], child["data_origin"]
    if kind == PLAN_PUBLISHED:
        payload = PlanPublishedEvent.model_validate_json(event["payload_json"])
        row = conn.execute(
            "SELECT d.effective_on,(SELECT CASE WHEN COUNT(*)=1 THEN MIN(org_id) END "
            "FROM product_plan_publish_operations "
            "WHERE plan_version_id=v.plan_version_id) AS org_id "
            "FROM product_plan_deliveries d JOIN product_plan_versions v USING(plan_version_id) "
            "JOIN product_plan_publications p ON p.plan_version_id=d.plan_version_id AND p.delivery_id=d.delivery_id "
            "AND p.child_id=d.child_id AND p.version=d.version AND p.effective_on=d.effective_on "
            "WHERE d.event_id=? AND d.plan_version_id=? AND d.child_id=? AND v.child_id=d.child_id "
            "AND d.version=? AND v.version=d.version AND v.status<>'draft'",
            (str(identifier), str(resource), child_id, version),
        ).fetchone()
        if (
            row is None
            or row["effective_on"] != payload.effective_on.isoformat()
            or identifier != uuid5(resource, PLAN_PUBLISHED)
        ):
            raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
        return Source(identifier, kind, resource, version, child_id, row["org_id"], origin)
    if kind == PLAN_WITHDRAWN and withdrawal_source_exists(conn):
        payload = PlanWithdrawnEvent.model_validate_json(event["payload_json"])
        row = withdrawal_source(conn, payload.withdrawal_id)
        if (
            row is None
            or (row["plan_version_id"], row["child_id"], row["version"], row["finished_at"])
            != (str(resource), child_id, version, event["occurred_at"])
            or identifier != withdrawal_event_id(resource)
        ):
            raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
        permit = GrantPermit.model_validate_json(row["permit_json"])
        if (
            permit.child_id != child_id
            or permit.data_origin != origin
            or permit.scope != "plan.write"
            or permit.purpose != "service"
        ):
            raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
        return Source(identifier, kind, resource, version, child_id, permit.org_id, origin)
    if kind == PLAN_DERIVED:
        payload = PlanDerivedEvent.model_validate_json(event["payload_json"])
        publication = derived_publication(conn, child_id, resource)
        if (
            publication is None
            or (publication.version, publication.occurred_at, publication.original_plan_version_id)
            != (version, event["occurred_at"], payload.original_plan_version_id)
            or identifier != uuid5(resource, PLAN_DERIVED)
        ):
            raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
        return Source(identifier, kind, resource, version, child_id, publication.org_id, origin, publication.author_id)
    if kind == REPORT_SIGNED and report_source_exists(conn):
        row = conn.execute(
            "SELECT org_id FROM product_report_versions WHERE report_version_id=? AND child_id=? "
            "AND version=? AND status='signed'",
            (str(resource), child_id, version),
        ).fetchone()
        if row is None or identifier != report_event_id(resource):
            raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
        return Source(identifier, kind, resource, version, child_id, row["org_id"], origin)
    if kind == ASSIGNED and collaboration_source_exists(conn):
        payload = AssignedEvent.model_validate_json(event["payload_json"])
        if (payload.collaboration_id, payload.revision) != (resource, version):
            raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
        row = conn.execute(
            "SELECT json_extract(h.snapshot_json,'$.after.owner_id') AS owner_id,"
            "json_extract(h.snapshot_json,'$.before.owner_id') AS previous_owner,"
            "json_extract(h.snapshot_json,'$.revision') AS revision,"
            "json_extract(h.snapshot_json,'$.occurred_at') AS occurred_at "
            "FROM product_collaborations c JOIN product_collaboration_history h USING(collaboration_id) "
            "WHERE c.collaboration_id=? AND c.org_id=? AND c.child_id=? AND h.revision=? AND c.revision>=h.revision",
            (str(resource), str(payload.org_id), child_id, version),
        ).fetchone()
        if (
            row is None
            or row["owner_id"] != str(payload.owner_id)
            or row["previous_owner"] == row["owner_id"]
            or row["revision"] != version
            or not row["occurred_at"]
            or datetime.fromisoformat(row["occurred_at"]).timestamp() != event["occurred_at"]
        ):
            raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)
        return Source(identifier, kind, resource, version, child_id, str(payload.org_id), origin, str(payload.owner_id))
    raise DeliveryUnavailable("SOURCE_MISMATCH", terminal=True)


def collaboration_source_exists(conn: sqlite3.Connection) -> bool:
    return (
        conn.execute(
            "SELECT COUNT(*) FROM main.sqlite_schema WHERE type='table' "
            "AND name IN ('product_collaborations','product_collaboration_history')"
        ).fetchone()[0]
        == 2
    )


def pinned_recipient(conn: sqlite3.Connection, source: Source) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM product_notification_targets WHERE event_id=?", (str(source.event_id),)
    ).fetchone()
    if row is None or (
        source.event_type in STAFF_EVENTS
        and (row["recipient_id"], row["org_id"])
        != (
            source.owner_id,
            source.organization,
        )
    ):
        raise DeliveryUnavailable("TARGET_UNVERIFIED", terminal=True)
    if source.event_type not in STAFF_EVENTS and row["org_id"] is not None:
        raise DeliveryUnavailable("TARGET_UNVERIFIED", terminal=True)
    return row


def current_assignment(conn: sqlite3.Connection, source: Source) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM product_collaborations c WHERE c.collaboration_id=? AND c.org_id=? AND c.child_id=? "
            "AND c.owner_id=? AND c.revision>=? AND NOT EXISTS ("
            "SELECT 1 FROM product_collaboration_history v "
            "WHERE v.collaboration_id=c.collaboration_id AND v.revision>? "
            "AND json_extract(v.snapshot_json,'$.before.owner_id') "
            "IS NOT json_extract(v.snapshot_json,'$.after.owner_id'))",
            (
                str(source.resource_id),
                source.organization,
                source.child_id,
                source.owner_id,
                source.resource_version,
                source.resource_version,
            ),
        ).fetchone()
        is not None
    )


def matches_guardian(
    conn: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    child: str,
    target: sqlite3.Row | None,
    now: datetime,
) -> bool:
    current = guardian_authority(conn, access.settings, identity, child, identity.user_id, now)
    return target is None or (target["recipient_id"], target["relationship_id"], target["consent_id"]) == (
        identity.user_id,
        current.relationship_id,
        current.consent_id,
    )


def require_recipient(conn: sqlite3.Connection, access: ProductAccess, source: Source, now: datetime) -> str:
    target = pinned_recipient(conn, source)
    recipient = target["recipient_id"]
    if source.event_type == ASSIGNED and not current_assignment(conn, source):
        raise DeliveryUnavailable("TARGET_SUPERSEDED", terminal=True)
    try:
        identity = access.identities.identity(conn, recipient, now=now)
        if source.event_type not in STAFF_EVENTS:
            if matches_guardian(conn, access, identity, source.child_id, target, now):
                return recipient
        elif eligible_staff(conn, access, source, target, identity, now):
            return recipient
    except ProductError as error:
        if error.status == 503:
            raise DeliveryUnavailable("AUTHORITY_UNAVAILABLE") from None
        if error.status not in (401, 403, 404, 409, 410):
            raise
    raise DeliveryUnavailable("RECIPIENT_DENIED")


def plan_recipient_member(identity: IdentityView, org: str, now: datetime) -> MembershipView | None:
    if identity.status != "active" or Role.CHILD in identity.roles:
        return None
    return next(
        (
            member
            for member in identity.memberships
            if member.org_id == org
            and member.role == Role.THERAPIST
            and member.status == "active"
            and member.expires_at > now
            and any(scope in member.actions for scope in PLAN_SCOPES)
        ),
        None,
    )


def eligible_staff(
    conn: sqlite3.Connection,
    access: ProductAccess,
    source: Source,
    target: sqlite3.Row,
    identity: IdentityView,
    now: datetime,
) -> bool:
    org = target["org_id"]
    if source.event_type == ASSIGNED:
        authority = CollaborationAuthority(access)
        member = authority.active(conn, identity, org, write=True)
        grants, scopes = authority.grants, DATA_SCOPES
    else:
        member = plan_recipient_member(identity, org, now)
        grants, scopes = GrantAccess(access.settings, access.clock), PLAN_SCOPES
    if member is None or (member.membership_id, member.revision) != (
        target["membership_id"],
        target["membership_revision"],
    ):
        return False
    resource = ChildResource(str(source.resource_id), source.child_id, source.data_origin, True)
    permits = conn.execute(
        "SELECT grant_id,grant_version FROM product_notification_target_grants WHERE event_id=?",
        (str(source.event_id),),
    ).fetchall()
    unavailable: ProductError | None = None
    for original in permits:
        for action in scopes:
            if action not in member.actions:
                continue
            try:
                permit = grants.for_identity(
                    conn,
                    identity,
                    resource,
                    action,
                    "service",
                    org,
                    original["grant_id"],
                    organization_only=True,
                )
            except ProductError as error:
                if error.status == 503:
                    unavailable = error
                elif error.status not in (403, 404):
                    raise
                continue
            if (
                permit.grant_version == original["grant_version"]
                and permit.relationship_id == target["relationship_id"]
                and any(
                    item.purpose == "service" and item.consent_id == target["consent_id"]
                    for item in permit.consent_bindings
                )
            ):
                return True
    if unavailable is not None:
        raise unavailable
    return False
