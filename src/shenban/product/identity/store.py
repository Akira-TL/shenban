import hashlib
import math
import secrets
import sqlite3
import unicodedata
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from shenban.product.audit_schema import SCHEMA as AUDIT_SCHEMA
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import (
    DEMO_PORTAL_TOKEN_PREFIX,
    ActiveSession,
    IdentityView,
    IssuedCredential,
    Role,
)
from shenban.product.organizations.roster import memberships
from shenban.product.organizations.schema import SCHEMA as ORGANIZATION_SCHEMA

SCHEMA = """
CREATE TABLE IF NOT EXISTS identity_users (
    user_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active', 'suspended')),
    created_at REAL NOT NULL,
    verified_at REAL
);
CREATE TABLE IF NOT EXISTS identity_roles (
    user_id TEXT NOT NULL REFERENCES identity_users(user_id),
    role TEXT NOT NULL,
    PRIMARY KEY (user_id, role)
);
CREATE TABLE IF NOT EXISTS identity_credentials (
    digest TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES identity_users(user_id),
    expires_at REAL NOT NULL,
    used_at REAL
);
CREATE TABLE IF NOT EXISTS identity_sessions (
    session_id TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL REFERENCES identity_users(user_id),
    expires_at REAL NOT NULL,
    revoked_at REAL
);
CREATE TABLE IF NOT EXISTS identity_login_attempts (
    client_key TEXT PRIMARY KEY,
    attempts INTEGER NOT NULL,
    window_start REAL NOT NULL
);
"""


def secret_digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_session_token(*, demo_portal: bool) -> str:
    prefix = DEMO_PORTAL_TOKEN_PREFIX if demo_portal else ""
    return prefix + secrets.token_urlsafe(32)


def csrf_token(token: str) -> str:
    return secret_digest(f"{token}/csrf")


def consume_credential(
    connection: sqlite3.Connection, credential: str, now: datetime, *, user_id: str | None = None
) -> str | None:
    row = connection.execute(
        "UPDATE identity_credentials SET used_at=? WHERE digest=? AND expires_at>? AND used_at IS NULL "
        "AND (? IS NULL OR user_id=?) RETURNING user_id",
        (now.timestamp(), secret_digest(credential), now.timestamp(), user_id, user_id),
    ).fetchone()
    return None if row is None else str(row[0])


def capabilities(roles: tuple[Role, ...]) -> tuple[str, ...]:
    allowed: set[str] = set()
    for role in roles:
        match role:
            case Role.CHILD:
                allowed.add("child.workspace")
            case Role.GUARDIAN:
                allowed.add("guardian.workspace")
            case Role.THERAPIST:
                allowed.add("therapist.workspace")
            case Role.COLLABORATOR | Role.TEACHER:
                allowed.add("collaboration.workspace")
            case _:
                allowed.add("operations.workspace")
    return tuple(sorted(allowed))


def expired() -> ProductError:
    return ProductError(401, "SESSION_EXPIRED", "身份凭证无效、已使用或已过期，请重新验证")


class IdentityStore:
    def __init__(self, settings: ProductSettings) -> None:
        self.settings = settings
        with connect(settings) as connection:
            connection.executescript(SCHEMA)
            connection.executescript(ORGANIZATION_SCHEMA)
            connection.executescript(AUDIT_SCHEMA)
            subject_index = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND tbl_name='identity_users' "
                "AND name='identity_provider_subject'"
            ).fetchone()
            columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(identity_users)")}
            if (
                subject_index
                and "verified_at" in columns
                and not connection.execute("SELECT 1 FROM identity_users WHERE identity_subject='' LIMIT 1").fetchone()
            ):
                return
            connection.execute("BEGIN IMMEDIATE")
            columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(identity_users)")}
            if "identity_provider" not in columns:
                connection.execute(
                    "ALTER TABLE identity_users ADD COLUMN identity_provider TEXT NOT NULL DEFAULT 'local_research'"
                )
            if "identity_subject" not in columns:
                connection.execute("ALTER TABLE identity_users ADD COLUMN identity_subject TEXT NOT NULL DEFAULT ''")
            if "verified_at" not in columns:
                connection.execute("ALTER TABLE identity_users ADD COLUMN verified_at REAL")
            connection.execute("UPDATE identity_users SET identity_subject = user_id WHERE identity_subject = ''")
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS identity_provider_subject "
                "ON identity_users(identity_provider, identity_subject)"
            )

    def check_exchange_limit(self, client: str, now: datetime) -> None:
        key = secret_digest(client)
        current = now.timestamp()
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT attempts, window_start FROM identity_login_attempts WHERE client_key = ?", (key,)
            ).fetchone()
            if row is None or current - row[1] >= 60:
                connection.execute(
                    "INSERT INTO identity_login_attempts VALUES (?, 1, ?) "
                    "ON CONFLICT(client_key) DO UPDATE SET attempts = 1, window_start = excluded.window_start",
                    (key, current),
                )
            elif row[0] >= self.settings.login_attempts_per_minute:
                raise ProductError(
                    429,
                    "RATE_LIMITED",
                    "身份验证请求较多，请稍后再试",
                    retryable=True,
                    retry_after=max(1, math.ceil(60 - (current - row[1]))),
                )
            else:
                connection.execute(
                    "UPDATE identity_login_attempts SET attempts = attempts + 1 WHERE client_key = ?", (key,)
                )

    def provision(self, name: str, roles: tuple[Role, ...], now: datetime) -> IssuedCredential:
        name = unicodedata.normalize("NFC", name.strip())
        if not 1 <= len(name) <= 30 or not roles:
            raise ValueError("显示名称须为1至30字，且至少有一个受控角色")
        roles = tuple(Role(role) for role in roles)
        user_id = str(uuid4())
        credential = secrets.token_urlsafe(32)
        expires_at = now + timedelta(seconds=self.settings.credential_ttl_seconds)
        with connect(self.settings) as connection:
            connection.execute(
                "INSERT INTO identity_users "
                "(user_id, display_name, status, created_at, identity_provider, identity_subject) "
                "VALUES (?, ?, 'active', ?, 'local_research', ?)",
                (user_id, name, now.timestamp(), user_id),
            )
            connection.executemany(
                "INSERT INTO identity_roles VALUES (?, ?)", ((user_id, role.value) for role in set(roles))
            )
            connection.execute(
                "INSERT INTO identity_credentials VALUES (?, ?, ?, NULL)",
                (secret_digest(credential), user_id, expires_at.timestamp()),
            )
        return IssuedCredential(user_id=user_id, expires_at=expires_at, credential=credential)

    def issue(self, user_id: str, now: datetime) -> IssuedCredential:
        credential = secrets.token_urlsafe(32)
        expires_at = now + timedelta(seconds=self.settings.credential_ttl_seconds)
        with connect(self.settings) as connection:
            self.identity(connection, user_id, now=now)
            connection.execute(
                "INSERT INTO identity_credentials VALUES (?, ?, ?, NULL)",
                (secret_digest(credential), user_id, expires_at.timestamp()),
            )
        return IssuedCredential(user_id=user_id, expires_at=expires_at, credential=credential)

    def identity(self, connection: sqlite3.Connection, user_id: str, *, now: datetime) -> IdentityView:
        row = connection.execute(
            "SELECT display_name, status, identity_provider, identity_subject, verified_at "
            "FROM identity_users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if row is None or row[1] != "active":
            raise expired()
        roles = tuple(
            Role(item[0])
            for item in connection.execute(
                "SELECT role FROM identity_roles WHERE user_id = ? ORDER BY role", (user_id,)
            )
        )
        member_views = memberships(connection, user_id, now, include_synthetic=self.settings.allow_synthetic_data)
        roles = tuple(sorted(set(roles) | {member.role for member in member_views if member.status == "active"}))
        return IdentityView(
            user_id=user_id,
            identity_provider=str(row[2]),
            identity_subject=str(row[3]),
            verified_at=datetime.fromtimestamp(row[4], UTC) if row[4] is not None else None,
            display_name=row[0],
            roles=roles,
            memberships=member_views,
            capabilities=capabilities(roles),
        )

    def exchange(self, credential: str, now: datetime, *, demo_portal: bool = False) -> ActiveSession:
        session_id = str(uuid4())
        expires_at = now + timedelta(seconds=self.settings.session_ttl_seconds)
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            user_id = consume_credential(connection, credential, now)
            if user_id is None:
                raise expired()
            identity = self.identity(connection, user_id, now=now)
            if demo_portal and (
                not self.settings.allow_synthetic_data or identity.identity_provider != "local_research"
            ):
                raise ProductError(403, "GRANT_DENIED", "直达演示仅适用于启用合成数据的本地研究身份")
            token = new_session_token(demo_portal=demo_portal)
            connection.execute(
                "INSERT INTO identity_sessions VALUES (?, ?, ?, ?, NULL)",
                (session_id, secret_digest(token), user_id, expires_at.timestamp()),
            )
        return ActiveSession(session_id=session_id, expires_at=expires_at, identity=identity, token=token)

    def authenticate(self, token: str | None, now: datetime) -> ActiveSession:
        if not token:
            raise expired()
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT session_id, user_id, expires_at, revoked_at FROM identity_sessions WHERE digest = ?",
                (secret_digest(token),),
            ).fetchone()
            if row is None or row[3] is not None or row[2] <= now.timestamp():
                raise expired()
            return ActiveSession(
                session_id=str(row[0]),
                expires_at=datetime.fromtimestamp(row[2], UTC),
                identity=self.identity(connection, str(row[1]), now=now),
                token=token,
            )

    def revoke(self, session: ActiveSession, now: datetime) -> None:
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE identity_sessions SET revoked_at = ? WHERE session_id = ? AND digest = ?",
                (now.timestamp(), session.session_id, secret_digest(session.token)),
            )

    def current_identity(self, connection: sqlite3.Connection, session: ActiveSession, now: datetime) -> IdentityView:
        row = connection.execute(
            "SELECT 1 FROM identity_sessions WHERE session_id = ? AND digest = ? AND user_id = ? "
            "AND revoked_at IS NULL AND expires_at > ?",
            (session.session_id, secret_digest(session.token), session.identity.user_id, now.timestamp()),
        ).fetchone()
        if row is None:
            raise expired()
        identity = self.identity(connection, session.identity.user_id, now=now)
        if (identity.identity_provider, identity.identity_subject) != (
            session.identity.identity_provider,
            session.identity.identity_subject,
        ):
            raise expired()
        return identity

    def assert_current(self, connection: sqlite3.Connection, session: ActiveSession, now: datetime, role: Role) -> None:
        identity = self.current_identity(connection, session, now)
        if role not in identity.roles:
            raise ProductError(403, "GRANT_DENIED", "当前身份不再拥有此项权限")
