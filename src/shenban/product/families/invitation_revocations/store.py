import sqlite3
from datetime import datetime
from uuid import uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.families.invitation_revocations.models import (
    FamilyInvitationRevocationOperation,
    RevokeFamilyInvitation,
    StoredRevocation,
)
from shenban.product.families.invitations.ownership import FamilyInvitationOwner, require_record_owner
from shenban.product.families.invitations.resources import FamilyInvitationEvent, FamilyInvitationView
from shenban.product.families.invitations.schema import read_record
from shenban.product.identity.store import secret_digest


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "家庭邀请撤回事实暂时无法核对，请稍后查询原操作", retryable=True)


def request_digest(child_id: str, invitation_id: str, body: RevokeFamilyInvitation) -> str:
    return secret_digest(f"{child_id}/{invitation_id}/{body.model_dump_json(by_alias=True)}")


def same_invitation(left: FamilyInvitationView, right: FamilyInvitationView) -> bool:
    lifecycle = {"status", "effective_status", "revision", "updated_at"}
    return left.model_dump(exclude=lifecycle) == right.model_dump(exclude=lifecycle)


def load_operation(
    connection: sqlite3.Connection,
    owner: FamilyInvitationOwner,
    operation_id: str,
) -> StoredRevocation | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT * FROM product_family_invitation_revocations WHERE actor_id = ? AND operation_id = ?",
        (owner.identity.user_id, operation_id),
    ).fetchone()
    if row is None:
        return None
    if (row["child_id"], row["family_id"], row["data_origin"]) != (
        str(owner.binding.child_id),
        str(owner.binding.family_id),
        owner.binding.data_origin,
    ):
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前主监护人可读取的家庭邀请撤回操作")
    try:
        body = RevokeFamilyInvitation(reason=row["reason"], expected_revision=row["expected_revision"])
        before = FamilyInvitationView.model_validate_json(row["before_json"])
        after = FamilyInvitationView.model_validate_json(row["after_json"])
        operation = FamilyInvitationRevocationOperation.model_validate_json(row["result_json"])
        if (
            operation.operation_id != operation_id
            or operation.child_id != row["child_id"]
            or operation.result != after
            or (after.invitation_id, after.child_id, after.family_id, after.inviter_id, after.data_origin)
            != (
                row["invitation_id"],
                row["child_id"],
                row["family_id"],
                owner.identity.user_id,
                row["data_origin"],
            )
            or before.status != "invited"
            or before.revision != body.expected_revision
            or after.status != "revoked"
            or after.effective_status != "revoked"
            or after.revision != before.revision + 1
            or after.accepted_by is not None
            or after.relationship_id is not None
            or not same_invitation(before, after)
            or after.updated_at.timestamp() != row["created_at"]
            or before.expires_at <= after.updated_at
            or request_digest(after.child_id, after.invitation_id, body) != row["request_digest"]
        ):
            raise unavailable()
    except (ValueError, TypeError, OverflowError):
        raise unavailable() from None
    current = read_record(connection, after.invitation_id, child_id=after.child_id, actor_id=owner.identity.user_id)
    require_record_owner(owner, current)
    if (
        not same_invitation(current.view, after)
        or current.view.status != "revoked"
        or current.view.revision < after.revision
    ):
        raise unavailable()
    return StoredRevocation(operation, before, body)


def append_event(
    connection: sqlite3.Connection,
    view: FamilyInvitationView,
    actor_id: str,
    request_id: str,
    now: datetime,
) -> None:
    action = "family_invitation.revoked"
    event = FamilyInvitationEvent(
        invitation_id=view.invitation_id,
        child_id=view.child_id,
        family_id=view.family_id,
        inviter_id=view.inviter_id,
        status="revoked",
        revision=view.revision,
    )
    connection.execute(
        "INSERT INTO product_audit_events "
        "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
        "request_id, server_time, result) VALUES (?, ?, NULL, ?, 'family_invitation', ?, ?, ?, NULL, ?, ?, 'success')",
        (
            str(uuid4()),
            actor_id,
            view.child_id,
            view.invitation_id,
            action,
            AuditDiff(fields=("status",), revision=view.revision).model_dump_json(by_alias=True),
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
