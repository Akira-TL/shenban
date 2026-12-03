import sqlite3
from dataclasses import dataclass
from datetime import datetime

from shenban.product.children.models import ConsentPurpose
from shenban.product.consents.issuance.models import ConsentPolicy, policy_digest
from shenban.product.errors import ProductError

RECOVERY_FLOORS = """
CREATE TABLE IF NOT EXISTS product_consent_recovery_floors (
    guardian_id TEXT NOT NULL,
    child_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    PRIMARY KEY(guardian_id,child_id,purpose)
);
"""

SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS product_schema_migrations (
    migration_id TEXT PRIMARY KEY,
    applied_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS product_consent_current (
    guardian_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    purpose TEXT NOT NULL,
    consent_id TEXT NOT NULL REFERENCES product_consents(consent_id),
    revision INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY(guardian_id, child_id, purpose)
);
CREATE TABLE IF NOT EXISTS product_consent_policy_snapshots (
    consent_id TEXT PRIMARY KEY REFERENCES product_consents(consent_id),
    policy_json TEXT NOT NULL
);
"""
    + RECOVERY_FLOORS
)


@dataclass(frozen=True)
class ConsentReference:
    child_id: str
    consent_id: str


def migrate_current_consents(connection: sqlite3.Connection, now: datetime) -> None:
    connection.executescript(SCHEMA)
    connection.execute("BEGIN IMMEDIATE")
    migration_id = "current-consent-20261201-v2"
    applied = connection.execute(
        "SELECT 1 FROM product_schema_migrations WHERE migration_id = ?", (migration_id,)
    ).fetchone()
    if applied is not None:
        return
    connection.execute(
        "DELETE FROM product_consent_current WHERE EXISTS (SELECT 1 FROM product_consents p "
        "JOIN product_consents peer ON peer.guardian_id = p.guardian_id AND peer.child_id = p.child_id "
        "AND peer.purpose = p.purpose AND peer.granted_at = p.granted_at AND peer.created_at = p.created_at "
        "AND peer.consent_id != p.consent_id WHERE p.consent_id = product_consent_current.consent_id)"
    )
    connection.execute(
        "INSERT INTO product_consent_current "
        "(guardian_id, child_id, purpose, consent_id, revision, created_at, updated_at) "
        "SELECT p.guardian_id, p.child_id, p.purpose, p.consent_id, 1, ?, p.updated_at "
        "FROM product_consents p WHERE NOT EXISTS (SELECT 1 FROM product_consents newer "
        "WHERE newer.guardian_id = p.guardian_id AND newer.child_id = p.child_id AND newer.purpose = p.purpose "
        "AND (newer.granted_at > p.granted_at OR (newer.granted_at = p.granted_at "
        "AND newer.created_at > p.created_at))) "
        "AND NOT EXISTS (SELECT 1 FROM product_consents peer WHERE peer.guardian_id = p.guardian_id "
        "AND peer.child_id = p.child_id AND peer.purpose = p.purpose AND peer.granted_at = p.granted_at "
        "AND peer.created_at = p.created_at AND peer.consent_id != p.consent_id) "
        "AND NOT EXISTS (SELECT 1 FROM product_consent_recovery_floors floor "
        "WHERE floor.guardian_id=p.guardian_id AND floor.child_id=p.child_id AND floor.purpose=p.purpose) "
        "AND NOT EXISTS (SELECT 1 FROM product_consent_current selected WHERE selected.guardian_id = p.guardian_id "
        "AND selected.child_id = p.child_id AND selected.purpose = p.purpose)",
        (now.timestamp(),),
    )
    connection.execute(
        "INSERT INTO product_schema_migrations (migration_id, applied_at) VALUES (?, ?)",
        (migration_id, now.timestamp()),
    )


def effective_consents(
    connection: sqlite3.Connection,
    guardian_id: str,
    purpose: ConsentPurpose,
    now: datetime,
    *,
    child_id: str | None = None,
) -> tuple[ConsentReference, ...]:
    rows = connection.execute(
        "SELECT p.child_id, p.consent_id FROM product_consent_current selected "
        "JOIN product_consents p ON p.consent_id = selected.consent_id "
        "AND p.guardian_id = selected.guardian_id AND p.child_id = selected.child_id "
        "AND p.purpose = selected.purpose JOIN product_children c ON c.child_id = p.child_id "
        "WHERE selected.guardian_id = ? AND selected.purpose = ? AND (? IS NULL OR selected.child_id = ?) "
        "AND p.data_origin = c.data_origin AND p.granted_at <= ? AND p.revoked_at IS NULL "
        "AND (p.expires_at IS NULL OR p.expires_at > ?)",
        (guardian_id, purpose, child_id, child_id, now.timestamp(), now.timestamp()),
    )
    return tuple(ConsentReference(str(row[0]), str(row[1])) for row in rows)


def store_policy_snapshot(connection: sqlite3.Connection, consent_id: str, policy: ConsentPolicy) -> None:
    previous = connection.execute(
        "SELECT snapshot.policy_json FROM product_consent_policy_snapshots snapshot "
        "JOIN product_consents p ON p.consent_id = snapshot.consent_id "
        "WHERE p.purpose = ? AND p.policy_version = ? AND p.data_origin = ? LIMIT 1",
        (policy.purpose, policy.policy_version, policy.data_origin),
    ).fetchone()
    if previous is not None and policy_digest(ConsentPolicy.model_validate_json(previous[0])) != policy_digest(policy):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "同一版本的用途文档出现不同内容，请联系服务负责人核对")
    connection.execute(
        "INSERT INTO product_consent_policy_snapshots (consent_id, policy_json) VALUES (?, ?)",
        (consent_id, policy.model_dump_json(by_alias=True)),
    )
