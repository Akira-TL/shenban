import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shenban.product.consents.current import effective_consents
from shenban.product.database import Clock, ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin
from shenban.product.grants.ownership import owner_scope
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.identity.store import IdentityStore, secret_digest


@dataclass(frozen=True)
class ChildActivity:
    child_id: str
    family_id: str
    primary_guardian_id: str
    actor_id: str
    data_origin: DataOrigin
    timezone: str


@dataclass(frozen=True)
class ActivityAuthority:
    activity: ChildActivity
    nickname: str
    relationship_id: str
    relationship_revision: int
    consent_id: str
    consent_revision: int
    expires_at: datetime | None


def denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "当前会话没有使用这个儿童工作区的有效授权")


def principal_child(connection: sqlite3.Connection, actor_id: str) -> str | None:
    row = connection.execute("SELECT child_id FROM product_child_principals WHERE actor_id = ?", (actor_id,)).fetchone()
    return str(row[0]) if row else None


def principal_provider(origin: DataOrigin) -> str:
    return "local_research" if origin == "synthetic" else "child_workspace"


def guardian_authority(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    guardian: IdentityView,
    child_id: str,
    actor_id: str,
    now: datetime,
) -> ActivityAuthority:
    owner = owner_scope(connection, settings, guardian, child_id, now)
    local = guardian.identity_provider == "local_research"
    if (
        Role.CHILD in guardian.roles
        or not guardian.identity_provider.strip()
        or not guardian.identity_subject.strip()
        or (owner.data_origin == "synthetic") != local
        or (
            not local
            and (
                guardian.identity_provider == "child_workspace"
                or guardian.verified_at is None
                or guardian.verified_at.tzinfo is None
                or guardian.verified_at.utcoffset() is None
                or guardian.verified_at > now
            )
        )
    ):
        raise denied()
    consents = effective_consents(connection, guardian.user_id, "service", now, child_id=child_id)
    if len(consents) != 1:
        raise denied()
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT f.family_id, f.timezone, c.nickname, p.revision, p.expires_at FROM product_children c "
        "JOIN product_families f ON f.family_id = c.owner_family_id "
        "JOIN product_consents p ON p.child_id = c.child_id AND p.guardian_id = f.primary_guardian_id "
        "WHERE c.child_id = ? AND f.primary_guardian_id = ? AND p.consent_id = ?",
        (child_id, guardian.user_id, consents[0].consent_id),
    ).fetchone()
    if row is None:
        raise denied()
    try:
        ZoneInfo(row["timezone"])
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭时区尚未核对") from None
    return ActivityAuthority(
        activity=ChildActivity(
            child_id, row["family_id"], guardian.user_id, actor_id, owner.data_origin, row["timezone"]
        ),
        nickname=row["nickname"],
        relationship_id=owner.relationship_id,
        relationship_revision=owner.relationship_revision,
        consent_id=consents[0].consent_id,
        consent_revision=row["revision"],
        expires_at=datetime.fromtimestamp(row["expires_at"], UTC) if row["expires_at"] is not None else None,
    )


def bound_authority(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    identities: IdentityStore,
    session: ActiveSession,
    identity: IdentityView,
    child_id: str,
    now: datetime,
) -> ActivityAuthority:
    if identity.roles != (Role.CHILD,) or identity.memberships or identity.identity_subject != identity.user_id:
        raise denied()
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT b.guardian_id, b.guardian_provider, b.guardian_subject, b.family_id, b.relationship_id, "
        "b.relationship_revision, b.consent_id, b.consent_revision, b.data_origin, "
        "b.expires_at, parent.expires_at AS parent_expires_at "
        "FROM product_child_sessions b "
        "JOIN product_child_principals p ON p.actor_id = b.actor_id AND p.child_id = b.child_id "
        "AND p.data_origin = b.data_origin "
        "JOIN identity_sessions parent ON parent.session_id = b.parent_session_id AND parent.user_id = b.guardian_id "
        "WHERE b.session_id = ? AND b.actor_id = ? AND b.child_id = ? AND b.activated_at <= ? AND b.expires_at > ? "
        "AND parent.revoked_at = b.activated_at AND parent.expires_at > ?",
        (session.session_id, identity.user_id, child_id, now.timestamp(), now.timestamp(), now.timestamp()),
    ).fetchone()
    if row is None or identity.identity_provider != principal_provider(row["data_origin"]):
        raise denied()
    guardian = identities.identity(connection, row["guardian_id"], now=now)
    if (guardian.identity_provider, guardian.identity_subject) != (row["guardian_provider"], row["guardian_subject"]):
        raise denied()
    scope = guardian_authority(connection, settings, guardian, child_id, identity.user_id, now)
    if (
        scope.activity.family_id != row["family_id"]
        or scope.relationship_id != row["relationship_id"]
        or scope.relationship_revision != row["relationship_revision"]
        or scope.consent_id != row["consent_id"]
        or scope.consent_revision != row["consent_revision"]
        or scope.activity.data_origin != row["data_origin"]
    ):
        raise denied()
    limit = min(
        datetime.fromtimestamp(row["expires_at"], UTC),
        datetime.fromtimestamp(row["parent_expires_at"], UTC),
        session.expires_at,
    )
    return replace(scope, expires_at=min(limit, scope.expires_at) if scope.expires_at is not None else limit)


def require_child_activity(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    identities: IdentityStore,
    session: ActiveSession,
    child_id: str,
    now: datetime,
) -> ChildActivity:
    return require_activity_authority(connection, settings, identities, session, child_id, now).activity


def require_activity_authority(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    identities: IdentityStore,
    session: ActiveSession,
    child_id: str,
    now: datetime,
) -> ActivityAuthority:
    identity = identities.current_identity(connection, session, now)
    bound = principal_child(connection, identity.user_id)
    if bound is not None:
        if bound != child_id:
            raise denied()
        return bound_authority(connection, settings, identities, session, identity, child_id, now)
    return guardian_authority(connection, settings, identity, child_id, identity.user_id, now)


def restricted_session(
    settings: ProductSettings, identities: IdentityStore, session: ActiveSession, clock: Clock
) -> ActiveSession | None:
    with connect(settings) as connection:
        connection.execute("BEGIN")
        child_id = principal_child(connection, session.identity.user_id)
        if child_id is None:
            return None
        now = clock()
        identity = identities.current_identity(connection, session, now)
        scope = bound_authority(connection, settings, identities, session, identity, child_id, now)
        return replace(session, identity=identity, expires_at=scope.expires_at or session.expires_at)


def retire_replaced_child_session(settings: ProductSettings, token: str, now: datetime) -> None:
    with connect(settings) as connection:
        connection.execute(
            "UPDATE identity_sessions SET revoked_at = ? WHERE digest = ? AND revoked_at IS NULL AND expires_at > ? "
            "AND EXISTS (SELECT 1 FROM product_child_sessions b WHERE b.session_id = identity_sessions.session_id "
            "AND b.actor_id = identity_sessions.user_id)",
            (now.timestamp(), secret_digest(token), now.timestamp()),
        )
