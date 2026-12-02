import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.families.invitation_acceptance.models import (
    AcceptanceSubmission,
    FamilyInvitationAccepted,
    RelationshipPermissionLimit,
)
from shenban.product.families.invitations.models import FamilyAcceptanceBinding, FamilyAcceptanceEvidence
from shenban.product.families.invitations.resources import FamilyInvitationRecord
from shenban.product.identity.models import IdentityView
from shenban.product.organizations.invitations.store import operation_id


def unavailable() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的家庭邀请接受回执")


def original(
    connection: sqlite3.Connection, identity: IdentityView, record: FamilyInvitationRecord
) -> FamilyInvitationAccepted:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT a.*, p.permission_json, p.created_at AS permission_created_at, "
        "g.guardian_id, g.child_id, g.role, g.verification_ref, g.verified_at, "
        "g.created_at AS relationship_created_at, g.created_by AS relationship_created_by, "
        "c.owner_family_id, c.data_origin "
        "FROM product_family_invitation_acceptances a "
        "JOIN product_family_relationship_permissions p ON p.relationship_id = a.relationship_id "
        "AND p.invitation_id = a.invitation_id "
        "JOIN guardian_children g ON g.relationship_id = a.relationship_id AND g.guardian_id = a.actor_id "
        "JOIN product_children c ON c.child_id = g.child_id "
        "WHERE a.invitation_id = ? AND a.actor_id = ? AND c.status='active'",
        (record.view.invitation_id, identity.user_id),
    ).fetchone()
    if row is None:
        raise unavailable()
    try:
        receipt = FamilyInvitationAccepted.model_validate_json(row["result_json"])
        evidence = FamilyAcceptanceEvidence.model_validate_json(row["evidence_json"])
        permission = RelationshipPermissionLimit.model_validate_json(row["permission_json"])
        view, prepared = record.view, record.prepared
        expected_binding = FamilyAcceptanceBinding(
            invitation=prepared.binding,
            acceptor_id=UUID(identity.user_id),
            identity_provider=identity.identity_provider,
            identity_subject=identity.identity_subject,
            recipient_ref=prepared.recipient_ref,
            recipient_identity_hash=prepared.recipient_identity_hash,
            prepared_receipt_digest=prepared.receipt_digest,
        )
        expected_permission = RelationshipPermissionLimit(
            relationship_id=receipt.relationship_id,
            invitation_id=view.invitation_id,
            guardian_id=identity.user_id,
            child_id=view.child_id,
            family_id=view.family_id,
            role="co_guardian",
            actions=view.scopes,
            policy_version=view.policy_version,
            policy_digest=view.policy_digest,
            data_origin=view.data_origin,
            created_at=receipt.accepted_at,
            updated_at=receipt.accepted_at,
            created_by=identity.user_id,
        )
        if (
            view.status != "accepted"
            or view.accepted_by != identity.user_id
            or receipt.invitation_id != view.invitation_id
            or receipt.relationship_id != view.relationship_id
            or receipt.relationship_id != row["relationship_id"]
            or receipt.relationship_revision != 1
            or receipt.invitation_revision != view.revision
            or receipt.invitation_revision != prepared.binding.invitation_revision + 1
            or receipt.accepted_by != identity.user_id
            or receipt.created_by != identity.user_id
            or receipt.child_id != view.child_id
            or receipt.family_id != view.family_id
            or receipt.target_id != view.family_id
            or receipt.data_origin != view.data_origin
            or receipt.policy_version != view.policy_version
            or receipt.policy_digest != view.policy_digest
            or receipt.scopes != view.scopes
            or "child.read" not in receipt.scopes
            or receipt.accepted_at != receipt.created_at
            or receipt.accepted_at != receipt.updated_at
            or receipt.accepted_at != view.updated_at
            or receipt.accepted_at.timestamp() != row["accepted_at"]
            or not view.created_at <= receipt.accepted_at < view.expires_at
            or evidence.binding != expected_binding
            or evidence.proof_digest != row["proof_digest"]
            or evidence.data_origin != view.data_origin
            or not evidence.identity_matched
            or not evidence.relationship_verified
            or not evidence.verified_at <= receipt.accepted_at < evidence.valid_until
            or not prepared.prepared_at <= receipt.accepted_at < prepared.valid_until
            or row["role"] != "co_guardian"
            or row["child_id"] != view.child_id
            or row["owner_family_id"] != view.family_id
            or row["data_origin"] != view.data_origin
            or row["verification_ref"] != evidence.verification_ref
            or row["verified_at"] != evidence.verified_at.timestamp()
            or row["relationship_created_at"] != receipt.accepted_at.timestamp()
            or row["relationship_created_by"] != identity.user_id
            or row["permission_created_at"] != receipt.accepted_at.timestamp()
            or permission != expected_permission
        ):
            raise ValueError
        return receipt
    except (ValueError, TypeError, KeyError):
        raise unavailable() from None


def stored_operation(
    connection: sqlite3.Connection, identity: IdentityView, record: FamilyInvitationRecord, operation: str
) -> FamilyInvitationAccepted:
    row = connection.execute(
        "SELECT result_json FROM product_family_acceptance_operations "
        "WHERE actor_id = ? AND invitation_id = ? AND operation_id = ?",
        (identity.user_id, record.view.invitation_id, operation),
    ).fetchone()
    if row is None:
        raise unavailable()
    try:
        receipt = FamilyInvitationAccepted.model_validate_json(row[0])
        expected = original(connection, identity, record).model_copy(update={"operation_id": operation})
        if receipt != expected:
            raise ValueError
        return receipt
    except (ValueError, TypeError):
        raise unavailable() from None


def store_operation(
    connection: sqlite3.Connection, receipt: FamilyInvitationAccepted, submission: AcceptanceSubmission, now: datetime
) -> None:
    connection.execute(
        "INSERT INTO product_family_acceptance_operations "
        "(actor_id, invitation_id, operation_id, key_digest, request_digest, result_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            receipt.accepted_by,
            receipt.invitation_id,
            receipt.operation_id,
            submission.key_digest,
            submission.request_digest,
            receipt.model_dump_json(by_alias=True),
            now.timestamp(),
        ),
    )


def cached(
    connection: sqlite3.Connection,
    identity: IdentityView,
    record: FamilyInvitationRecord,
    submission: AcceptanceSubmission,
    now: datetime,
) -> FamilyInvitationAccepted | None:
    row = connection.execute(
        "SELECT invitation_id, request_digest, operation_id FROM product_family_acceptance_operations "
        "WHERE actor_id = ? AND key_digest = ?",
        (identity.user_id, submission.key_digest),
    ).fetchone()
    if row is not None and (row[0] != record.view.invitation_id or row[1] != submission.request_digest):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的家庭接受内容")
    if row is None and record.view.status != "accepted":
        return None
    if record.view.accepted_by != identity.user_id:
        raise unavailable()
    receipt = original(connection, identity, record)
    relation = connection.execute(
        "SELECT status, archived_at FROM guardian_children WHERE relationship_id = ?", (receipt.relationship_id,)
    ).fetchone()
    if relation is None or relation[0] != "verified" or relation[1] is not None:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "原监护关系已停止，重复接受不会恢复，请联系主监护人")
    if row is not None:
        return stored_operation(connection, identity, record, str(row[2]))
    repeated = receipt.model_copy(update={"operation_id": operation_id(submission.key)})
    store_operation(connection, repeated, submission, now)
    return repeated
