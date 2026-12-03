import sqlite3
from uuid import UUID

from pydantic import ValidationError

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, IdentityView
from shenban.product.organizations.invitations.models import (
    InvitationAcceptanceBinding,
    InvitationAccepted,
    StoredInvitationEvidence,
)
from shenban.product.organizations.invitations.store import InvitationRecord, read_invitation


def unavailable() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有可读取的邀请接受回执")


def validate_receipt(
    row: sqlite3.Row, identity: IdentityView, record: InvitationRecord, operation_id: str
) -> InvitationAccepted:
    try:
        receipt = InvitationAccepted.model_validate_json(row["result_json"])
        evidence = StoredInvitationEvidence.model_validate_json(row["evidence_json"])
    except ValidationError:
        raise unavailable() from None
    view = record.view
    if (
        receipt.invitation_id != view.invitation_id
        or receipt.operation_id != operation_id
        or receipt.membership_id != view.membership_id
        or receipt.target_id != view.target_id
        or receipt.accepted_by != identity.user_id
        or receipt.data_origin != view.data_origin
        or receipt.invitation_revision != view.revision
        or receipt.accepted_at.timestamp() != row["invitation_accepted_at"]
        or receipt.accepted_at.timestamp() != row["evidence_accepted_at"]
        or evidence.user_id != identity.user_id
        or evidence.proof_digest != row["proof_digest"]
        or evidence.data_origin != view.data_origin
        or not evidence.identity_matched
        or not evidence.verification_ref.strip()
        or not evidence.verified_at <= receipt.accepted_at < evidence.valid_until
        or not view.created_at <= receipt.accepted_at < view.expires_at
        or receipt.accepted_at >= view.member_expires_at
    ):
        raise unavailable()
    expected = InvitationAcceptanceBinding(
        identity_provider=identity.identity_provider,
        identity_subject=identity.identity_subject,
        invitation_id=UUID(view.invitation_id),
        org_id=UUID(view.target_id),
        invitation_revision=view.revision - 1,
        invitee_identity_hash=view.invitee_identity_hash,
        recipient_ref=record.recipient_ref,
        policy_version=view.policy_version,
        policy_digest=record.policy_digest,
    )
    actual = InvitationAcceptanceBinding(
        identity_provider=evidence.identity_provider,
        identity_subject=evidence.identity_subject,
        invitation_id=evidence.invitation_id,
        org_id=evidence.org_id,
        invitation_revision=evidence.invitation_revision,
        invitee_identity_hash=evidence.invitee_identity_hash,
        recipient_ref=evidence.recipient_ref,
        policy_version=evidence.policy_version,
        policy_digest=evidence.policy_digest,
    )
    if actual != expected or (view.data_origin == "synthetic") != (identity.identity_provider == "local_research"):
        raise unavailable()
    return receipt


class MemberInvitationAcceptanceReads:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities

    def operation(self, session: ActiveSession, invitation_id: str, operation_id: str) -> InvitationAccepted:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            identity = self.identities.current_identity(connection, session, now)
            return stored_acceptance(
                connection, identity, invitation_id, operation_id, self.settings.allow_synthetic_data
            )


def stored_acceptance(
    connection: sqlite3.Connection,
    identity: IdentityView,
    invitation_id: str,
    operation_id: str,
    allow_synthetic: bool,
) -> InvitationAccepted:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT op.result_json, e.evidence_json, e.proof_digest, "
        "e.accepted_at AS evidence_accepted_at, i.accepted_at AS invitation_accepted_at "
        "FROM product_member_invitation_operations op "
        "JOIN product_member_invitations i ON i.invitation_id = op.resource_id AND i.org_id = op.org_id "
        "JOIN product_organizations o ON o.org_id = i.org_id AND o.data_origin = i.data_origin "
        "JOIN product_memberships m ON m.membership_id = i.membership_id AND m.org_id = i.org_id "
        "AND m.user_id = i.accepted_by AND m.activation_kind = 'accepted_invitation' "
        "AND m.activation_ref = i.invitation_id "
        "JOIN product_invitation_acceptance_evidence e ON e.invitation_id = i.invitation_id "
        "AND e.user_id = i.accepted_by "
        "WHERE op.actor_id = ? AND op.kind = 'accept' AND op.operation_id = ? AND op.resource_id = ? "
        "AND i.status = 'accepted' AND i.accepted_by = ? AND (? OR i.data_origin = 'real')",
        (identity.user_id, operation_id, invitation_id, identity.user_id, allow_synthetic),
    ).fetchone()
    if row is None:
        raise unavailable()
    record = read_invitation(connection, invitation_id)
    return validate_receipt(row, identity, record, operation_id)
