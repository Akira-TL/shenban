import sqlite3
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import TypeAdapter

from shenban.product.audit_schema import SCHEMA as AUDIT_SCHEMA
from shenban.product.audit_schema import AuditDiff
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.families.invitations.models import FamilyInvitationPolicy, PreparedFamilyInvitee
from shenban.product.families.invitations.policy import policy_digest
from shenban.product.families.invitations.resources import (
    FamilyInvitationEvent,
    FamilyInvitationRecord,
    FamilyInvitationView,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_family_invitation_policies (
    family_id TEXT NOT NULL REFERENCES product_families(family_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    policy_version TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    policy_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(family_id, child_id, policy_version)
);
CREATE TABLE IF NOT EXISTS product_family_invitations (
    invitation_id TEXT PRIMARY KEY,
    family_id TEXT NOT NULL REFERENCES product_families(family_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    inviter_id TEXT NOT NULL REFERENCES identity_users(user_id),
    created_by TEXT NOT NULL REFERENCES identity_users(user_id),
    recipient_identity_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role = 'co_guardian'),
    scopes_json TEXT NOT NULL,
    expires_at REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('invited', 'accepted', 'expired', 'revoked')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    policy_version TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    prepared_json TEXT NOT NULL,
    token_digest TEXT NOT NULL,
    accepted_by TEXT REFERENCES identity_users(user_id),
    relationship_id TEXT REFERENCES guardian_children(relationship_id),
    data_origin TEXT NOT NULL CHECK(data_origin IN ('synthetic', 'real')),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    CHECK(status != 'accepted' OR (accepted_by IS NOT NULL AND relationship_id IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS product_family_pending_recipient
ON product_family_invitations(child_id, recipient_identity_hash) WHERE status = 'invited';
CREATE INDEX IF NOT EXISTS product_family_invitation_page
ON product_family_invitations(inviter_id, child_id, created_at, invitation_id);
CREATE TABLE IF NOT EXISTS product_family_invitation_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    kind TEXT NOT NULL CHECK(kind IN ('create', 'accept', 'revoke')),
    operation_id TEXT NOT NULL,
    resource_id TEXT NOT NULL REFERENCES product_family_invitations(invitation_id),
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, kind, key_digest),
    UNIQUE(actor_id, kind, operation_id)
);
CREATE TABLE IF NOT EXISTS product_outbox (
    event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, resource_id TEXT NOT NULL,
    child_id TEXT, resource_version INTEGER NOT NULL, occurred_at REAL NOT NULL,
    payload_json TEXT NOT NULL, delivered_at REAL,
    UNIQUE(event_type, resource_id, resource_version)
);
CREATE TRIGGER IF NOT EXISTS product_family_policy_no_update
BEFORE UPDATE ON product_family_invitation_policies BEGIN SELECT RAISE(ABORT, 'immutable family policy'); END;
CREATE TRIGGER IF NOT EXISTS product_family_policy_no_delete
BEFORE DELETE ON product_family_invitation_policies BEGIN SELECT RAISE(ABORT, 'immutable family policy'); END;
CREATE TRIGGER IF NOT EXISTS product_family_operation_no_update
BEFORE UPDATE ON product_family_invitation_operations BEGIN SELECT RAISE(ABORT, 'immutable family operation'); END;
CREATE TRIGGER IF NOT EXISTS product_family_operation_no_delete
BEFORE DELETE ON product_family_invitation_operations BEGIN SELECT RAISE(ABORT, 'immutable family operation'); END;
CREATE TRIGGER IF NOT EXISTS product_family_invitation_binding_immutable
BEFORE UPDATE OF invitation_id, family_id, child_id, inviter_id, recipient_identity_hash,
name, role, scopes_json, expires_at, policy_version, policy_digest, prepared_json,
token_digest, data_origin, created_at ON product_family_invitations
BEGIN SELECT RAISE(ABORT, 'immutable family invitation'); END;
"""


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as connection:
        connection.executescript(AUDIT_SCHEMA)
        connection.executescript(SCHEMA)
        connection.execute("BEGIN IMMEDIATE")
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(product_family_invitations)")}
        if "created_by" not in columns:
            connection.execute(
                "ALTER TABLE product_family_invitations ADD COLUMN created_by TEXT REFERENCES identity_users(user_id)"
            )
        missing = connection.execute(
            "SELECT invitation_id FROM product_family_invitations WHERE created_by IS NULL"
        ).fetchall()
        for row in missing:
            actors = connection.execute(
                "SELECT DISTINCT actor_id FROM product_family_invitation_operations "
                "WHERE kind = 'create' AND resource_id = ?",
                (str(row[0]),),
            ).fetchall()
            if len(actors) != 1:
                raise ProductError(503, "SERVICE_UNAVAILABLE", "旧家庭邀请缺少唯一创建操作事实，不能推定创建者")
            connection.execute(
                "UPDATE product_family_invitations SET created_by = ? WHERE invitation_id = ?",
                (str(actors[0][0]), str(row[0])),
            )
        connection.execute("""CREATE TRIGGER IF NOT EXISTS product_family_invitation_creator_immutable
            BEFORE UPDATE OF created_by ON product_family_invitations
            BEGIN SELECT RAISE(ABORT, 'immutable family creator'); END""")
        connection.execute("""CREATE TRIGGER IF NOT EXISTS product_family_invitation_creator_required
            BEFORE INSERT ON product_family_invitations WHEN NEW.created_by IS NULL
            BEGIN SELECT RAISE(ABORT, 'family creator required'); END""")


def read_record(
    connection: sqlite3.Connection, invitation_id: str, *, child_id: str | None = None, actor_id: str | None = None
) -> FamilyInvitationRecord:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT * FROM product_family_invitations WHERE invitation_id = ? "
        "AND (? IS NULL OR child_id = ?) AND (? IS NULL OR inviter_id = ?)",
        (invitation_id, child_id, child_id, actor_id, actor_id),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前可读取的家庭邀请")
    try:
        prepared = PreparedFamilyInvitee.model_validate_json(row["prepared_json"])
        binding = prepared.binding
        view = FamilyInvitationView(
            invitation_id=row["invitation_id"],
            family_id=row["family_id"],
            child_id=row["child_id"],
            inviter_id=row["inviter_id"],
            name=row["name"],
            role=row["role"],
            scopes=TypeAdapter(tuple[str, ...]).validate_json(row["scopes_json"]),
            expires_at=binding.expires_at,
            status=row["status"],
            effective_status=row["status"],
            revision=row["revision"],
            policy_version=row["policy_version"],
            policy_digest=row["policy_digest"],
            accepted_by=row["accepted_by"],
            relationship_id=row["relationship_id"],
            created_at=datetime.fromtimestamp(row["created_at"], UTC),
            updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
            created_by=row["created_by"],
            data_origin=row["data_origin"],
        )
        if (
            str(binding.invitation_id) != view.invitation_id
            or str(binding.owner.child_id) != view.child_id
            or str(binding.owner.family_id) != view.family_id
            or str(binding.owner.inviter_id) != view.inviter_id
            or binding.owner.data_origin != view.data_origin
            or binding.policy_version != view.policy_version
            or binding.policy_digest != row["policy_digest"]
            or binding.role != view.role
            or prepared.recipient_identity_hash != row["recipient_identity_hash"]
            or binding.expires_at.timestamp() != row["expires_at"]
        ):
            raise ValueError
        return FamilyInvitationRecord(view, prepared, str(row["token_digest"]))
    except (ValueError, TypeError, KeyError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭邀请资料暂时无法核对，请重新读取") from None


def capture_policy(
    connection: sqlite3.Connection, family_id: str, child_id: str, policy: FamilyInvitationPolicy, now: datetime
) -> str:
    digest = policy_digest(policy)
    previous = connection.execute(
        "SELECT policy_digest FROM product_family_invitation_policies "
        "WHERE family_id = ? AND child_id = ? AND policy_version = ?",
        (family_id, child_id, policy.policy_version),
    ).fetchone()
    if previous is not None and previous[0] != digest:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "家庭邀请政策同一版本出现不同内容，请重新核对")
    if previous is None:
        connection.execute(
            "INSERT INTO product_family_invitation_policies VALUES (?, ?, ?, ?, ?, ?)",
            (
                family_id,
                child_id,
                policy.policy_version,
                digest,
                policy.model_dump_json(by_alias=True),
                now.timestamp(),
            ),
        )
    return digest


def audit_event(
    connection: sqlite3.Connection,
    view: FamilyInvitationView,
    action: str,
    request_id: str,
    now: datetime,
    *,
    actor_id: str,
) -> None:
    event = FamilyInvitationEvent(
        invitation_id=view.invitation_id,
        child_id=view.child_id,
        family_id=view.family_id,
        inviter_id=view.inviter_id,
        status=view.status,
        revision=view.revision,
    )
    connection.execute(
        "INSERT INTO product_audit_events "
        "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
        "request_id, server_time, result) "
        "VALUES (?, ?, NULL, ?, 'family_invitation', ?, ?, ?, NULL, ?, ?, 'success')",
        (
            str(uuid4()),
            actor_id,
            view.child_id,
            view.invitation_id,
            action,
            AuditDiff(fields=("name", "role", "expiresAt", "status"), revision=view.revision).model_dump_json(
                by_alias=True
            ),
            request_id,
            now.timestamp(),
        ),
    )
    connection.execute(
        "INSERT INTO product_outbox "
        "(event_id, event_type, resource_id, child_id, resource_version, occurred_at, payload_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            str(uuid4()),
            action,
            view.invitation_id,
            view.child_id,
            view.revision,
            now.timestamp(),
            event.model_dump_json(by_alias=True),
        ),
    )
