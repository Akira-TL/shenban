import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.organizations.invitations.models import MemberInvitation, MemberPolicy
from shenban.product.organizations.invitations.policy import policy_digest


@dataclass(frozen=True)
class InvitationRecord:
    view: MemberInvitation
    inviter_provider: str
    inviter_subject: str
    inviter_membership_id: str
    inviter_membership_revision: int
    recipient_ref: str
    policy_digest: str
    token_digest: str


def read_invitation(
    connection: sqlite3.Connection, invitation_id: str, *, org_id: str | None = None
) -> InvitationRecord:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT * FROM product_member_invitations WHERE invitation_id = ? AND (? IS NULL OR org_id = ?)",
        (invitation_id, org_id, org_id),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可读取的机构邀请")
    return invitation_from_row(row)


def invitation_from_row(row: sqlite3.Row) -> InvitationRecord:
    lists = TypeAdapter(tuple[str, ...])
    view = MemberInvitation(
        invitation_id=row["invitation_id"],
        inviter_id=row["inviter_id"],
        invitee_identity_hash=row["invitee_identity_hash"],
        target_id=row["org_id"],
        name=row["name"],
        role=row["role"],
        scopes=lists.validate_json(row["actions_json"]),
        resource_ids=lists.validate_json(row["resources_json"]),
        expires_at=datetime.fromtimestamp(row["expires_at"], UTC),
        member_expires_at=datetime.fromtimestamp(row["member_expires_at"], UTC),
        accepted_by=row["accepted_by"],
        membership_id=row["membership_id"],
        status=row["status"],
        revision=row["revision"],
        policy_version=row["policy_version"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
        data_origin=row["data_origin"],
    )
    return InvitationRecord(
        view,
        row["inviter_provider"],
        row["inviter_subject"],
        row["inviter_membership_id"],
        row["inviter_membership_revision"],
        row["recipient_ref"],
        row["policy_digest"],
        row["token_digest"],
    )


def current_view(view: MemberInvitation, now: datetime) -> MemberInvitation:
    if view.status == "invited" and view.expires_at <= now:
        return view.model_copy(update={"status": "expired"})
    return view


def capture_policy(connection: sqlite3.Connection, policy: MemberPolicy, now: datetime) -> str:
    digest = policy_digest(policy)
    previous = connection.execute(
        "SELECT policy_digest FROM product_member_policy_versions WHERE org_id = ? AND policy_version = ?",
        (str(policy.org_id), policy.policy_version),
    ).fetchone()
    if previous is not None and previous[0] != digest:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "机构权限政策同一版本出现不同内容，请联系管理员")
    if previous is None:
        connection.execute(
            "INSERT INTO product_member_policy_versions VALUES (?, ?, ?, ?, ?)",
            (str(policy.org_id), policy.policy_version, digest, policy.model_dump_json(by_alias=True), now.timestamp()),
        )
    return digest


def audit(
    connection: sqlite3.Connection,
    actor_id: str,
    org_id: str,
    invitation_id: str,
    action: str,
    fields: tuple[str, ...],
    revision: int,
    request_id: str,
    now: datetime,
    *,
    resource_type: Literal["member_invitation", "membership"] = "member_invitation",
) -> None:
    connection.execute(
        "INSERT INTO product_audit_events "
        "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
        "request_id, server_time, result) "
        "VALUES (?, ?, ?, NULL, ?, ?, ?, ?, NULL, ?, ?, 'success')",
        (
            str(uuid4()),
            actor_id,
            org_id,
            resource_type,
            invitation_id,
            action,
            AuditDiff(fields=fields, revision=revision).model_dump_json(by_alias=True),
            request_id,
            now.timestamp(),
        ),
    )


def operation_id(key: str) -> str:
    try:
        return str(UUID(key))
    except ValueError:
        return str(uuid4())
