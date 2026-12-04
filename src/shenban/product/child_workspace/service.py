import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from shenban.product.child_workspace.access import (
    ActivityAuthority,
    bound_authority,
    denied,
    guardian_authority,
    principal_child,
    principal_provider,
)
from shenban.product.database import Clock, ProductSettings, connect
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.identity.store import IdentityStore, expired, new_session_token, secret_digest


@dataclass(frozen=True)
class WorkspaceSession:
    session: ActiveSession
    authority: ActivityAuthority | None
    replaced: bool = False


def child_identity(
    connection: sqlite3.Connection, identities: IdentityStore, authority: ActivityAuthority, now: datetime
) -> IdentityView:
    activity = authority.activity
    row = connection.execute(
        "SELECT actor_id, data_origin FROM product_child_principals WHERE child_id = ?", (activity.child_id,)
    ).fetchone()
    if row is None:
        actor_id = str(uuid4())
        provider = principal_provider(activity.data_origin)
        connection.execute(
            "INSERT INTO identity_users "
            "(user_id, display_name, status, created_at, identity_provider, identity_subject) "
            "VALUES (?, '儿童模式', 'active', ?, ?, ?)",
            (actor_id, now.timestamp(), provider, actor_id),
        )
        connection.execute("INSERT INTO identity_roles (user_id, role) VALUES (?, 'child')", (actor_id,))
        connection.execute(
            "INSERT INTO product_child_principals (actor_id, child_id, data_origin) VALUES (?, ?, ?)",
            (actor_id, activity.child_id, activity.data_origin),
        )
    else:
        if row[1] != activity.data_origin:
            raise denied()
        actor_id = str(row[0])
    return identities.identity(connection, actor_id, now=now)


class ChildWorkspace:
    def __init__(self, settings: ProductSettings, identities: IdentityStore, clock: Clock) -> None:
        self.settings, self.identities, self.clock = settings, identities, clock

    def current(self, session: ActiveSession) -> WorkspaceSession:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            identity = self.identities.current_identity(connection, session, now)
            child_id = principal_child(connection, identity.user_id)
            if child_id is None:
                if Role.GUARDIAN not in identity.roles or Role.CHILD in identity.roles:
                    raise denied()
                return WorkspaceSession(session, None)
            scope = bound_authority(connection, self.settings, self.identities, session, identity, child_id, now)
            return WorkspaceSession(session, scope)

    def activate(self, session: ActiveSession, child_id: str) -> WorkspaceSession:
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = self.clock()
            identity = self.identities.current_identity(connection, session, now)
            existing = principal_child(connection, identity.user_id)
            if existing is not None:
                if existing != child_id:
                    raise denied()
                scope = bound_authority(connection, self.settings, self.identities, session, identity, child_id, now)
                return WorkspaceSession(session, scope)
            scope = guardian_authority(connection, self.settings, identity, child_id, identity.user_id, now)
            row = connection.execute(
                "SELECT expires_at FROM identity_sessions WHERE session_id = ?", (session.session_id,)
            ).fetchone()
            expires_at = datetime.fromtimestamp(row[0], UTC)
            if scope.expires_at is not None:
                expires_at = min(expires_at, scope.expires_at)
            if int((expires_at - now).total_seconds()) < 1:
                raise expired()
            child = child_identity(connection, self.identities, scope, now)
            token = new_session_token(demo_portal=session.demo_portal)
            restricted = ActiveSession(str(uuid4()), expires_at, child, token)
            connection.execute(
                "INSERT INTO identity_sessions (session_id,digest,user_id,expires_at,revoked_at) VALUES (?,?,?,?,NULL)",
                (restricted.session_id, secret_digest(token), child.user_id, expires_at.timestamp()),
            )
            connection.execute(
                "UPDATE identity_sessions SET revoked_at = ? WHERE session_id = ? "
                "AND user_id = ? AND revoked_at IS NULL",
                (now.timestamp(), session.session_id, identity.user_id),
            )
            connection.execute(
                "INSERT INTO product_child_sessions (session_id, actor_id, child_id, data_origin, family_id, "
                "guardian_id, guardian_provider, guardian_subject, parent_session_id, relationship_id, "
                "relationship_revision, consent_id, consent_revision, activated_at, expires_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    restricted.session_id,
                    child.user_id,
                    child_id,
                    scope.activity.data_origin,
                    scope.activity.family_id,
                    identity.user_id,
                    identity.identity_provider,
                    identity.identity_subject,
                    session.session_id,
                    scope.relationship_id,
                    scope.relationship_revision,
                    scope.consent_id,
                    scope.consent_revision,
                    now.timestamp(),
                    expires_at.timestamp(),
                ),
            )
            bound = bound_authority(connection, self.settings, self.identities, restricted, child, child_id, now)
            return WorkspaceSession(restricted, bound, replaced=True)
