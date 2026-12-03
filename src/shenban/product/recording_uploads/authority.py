import sqlite3
from datetime import datetime

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import (
    ActivityAuthority,
    bound_authority,
    guardian_authority,
    principal_child,
    principal_provider,
)
from shenban.product.children.models import ConsentPurpose
from shenban.product.errors import ProductError
from shenban.product.grants.consents import bind_consents, current_consents
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.recording_uploads.models import UploadBinding


def denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "这份录音的账号、儿童或用途授权已不可用")


def retention_unapproved() -> ProductError:
    return ProductError(503, "RETENTION_POLICY_UNAVAILABLE", "正式录音采集的保留政策尚未批准")


def binding(
    connection: sqlite3.Connection,
    identity: IdentityView,
    session_id: str,
    scope: ActivityAuthority,
    purpose: ConsentPurpose,
    now: datetime,
) -> UploadBinding:
    activity = scope.activity
    if activity.data_origin != "synthetic":
        raise retention_unapproved()
    consents = current_consents(connection, activity.primary_guardian_id, activity.child_id, activity.data_origin, now)
    purposes: tuple[ConsentPurpose, ...] = ("service",) if purpose == "service" else ("service", purpose)
    bindings = bind_consents(consents, purposes, scope.consent_id)
    return UploadBinding(
        session_id=session_id,
        actor_id=identity.user_id,
        provider=identity.identity_provider,
        subject=identity.identity_subject,
        guardian_id=activity.primary_guardian_id,
        family_id=activity.family_id,
        relationship_id=scope.relationship_id,
        relationship_revision=scope.relationship_revision,
        service_revision=scope.consent_revision,
        child_id=activity.child_id,
        purpose=purpose,
        data_origin="synthetic",
        consent_bindings=bindings,
    )


def request_binding(
    connection: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    child_id: str,
    purpose: ConsentPurpose,
) -> UploadBinding:
    now = access.clock()
    identity = access.identities.current_identity(connection, session, now)
    child = principal_child(connection, identity.user_id)
    if child is None:
        scope = guardian_authority(connection, access.settings, identity, child_id, identity.user_id, now)
    elif child == child_id:
        scope = bound_authority(connection, access.settings, access.identities, session, identity, child_id, now)
    else:
        raise denied()
    return binding(connection, identity, session.session_id, scope, purpose, now)


def worker_identity(
    connection: sqlite3.Connection, access: ProductAccess, original: UploadBinding, now: datetime
) -> IdentityView:
    session = connection.execute(
        "SELECT 1 FROM identity_sessions WHERE session_id = ? AND user_id = ? "
        "AND revoked_at IS NULL AND expires_at > ?",
        (original.session_id, original.actor_id, now.timestamp()),
    ).fetchone()
    if session is None:
        raise denied()
    identity = access.identities.identity(connection, original.actor_id, now=now)
    if (identity.identity_provider, identity.identity_subject) != (original.provider, original.subject):
        raise denied()
    return identity


def verify_worker(connection: sqlite3.Connection, access: ProductAccess, original: UploadBinding) -> ActivityAuthority:
    now = access.clock()
    identity = worker_identity(connection, access, original, now)
    guardian = access.identities.identity(connection, original.guardian_id, now=now)
    child = principal_child(connection, original.actor_id)
    if child is not None:
        if (
            child != original.child_id
            or identity.roles != (Role.CHILD,)
            or identity.memberships
            or identity.identity_subject != identity.user_id
            or identity.identity_provider != principal_provider("synthetic")
        ):
            raise denied()
        matched = connection.execute(
            "SELECT 1 FROM product_child_sessions b JOIN product_child_principals p ON p.actor_id = b.actor_id "
            "AND p.child_id = b.child_id AND p.data_origin = b.data_origin "
            "JOIN identity_sessions parent ON parent.session_id = b.parent_session_id "
            "AND parent.user_id = b.guardian_id "
            "WHERE b.session_id = ? AND b.actor_id = ? AND b.child_id = ? AND b.guardian_id = ? "
            "AND b.guardian_provider = ? AND b.guardian_subject = ? AND b.relationship_id = ? "
            "AND b.relationship_revision = ? AND b.family_id = ? AND b.data_origin = 'synthetic' "
            "AND b.consent_id = ? AND b.consent_revision = ? AND b.activated_at <= ? AND b.expires_at > ? "
            "AND parent.revoked_at = b.activated_at AND parent.expires_at > ?",
            (
                original.session_id,
                original.actor_id,
                child,
                guardian.user_id,
                guardian.identity_provider,
                guardian.identity_subject,
                original.relationship_id,
                original.relationship_revision,
                original.family_id,
                next(item.consent_id for item in original.consent_bindings if item.purpose == "service"),
                original.service_revision,
                now.timestamp(),
                now.timestamp(),
                now.timestamp(),
            ),
        ).fetchone()
        if matched is None:
            raise denied()
    elif identity.user_id != guardian.user_id:
        raise denied()
    scope = guardian_authority(connection, access.settings, guardian, original.child_id, identity.user_id, now)
    if binding(connection, identity, original.session_id, scope, original.purpose, now) != original:
        raise denied()
    return scope
