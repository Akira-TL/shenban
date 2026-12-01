import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.families.invitation_acceptance.events import record_events
from shenban.product.families.invitation_acceptance.guards import (
    authorize,
    inviter_state,
    no_relationship,
    ready,
    recipient,
)
from shenban.product.families.invitation_acceptance.models import (
    AcceptanceSnapshot,
    AcceptanceSubmission,
    FamilyInvitationAccepted,
    RelationshipPermissionLimit,
)
from shenban.product.families.invitation_acceptance.receipts import cached, store_operation
from shenban.product.families.invitations.models import FamilyAcceptanceBinding
from shenban.product.families.invitations.policy import FamilyInvitationAuthority, denied
from shenban.product.families.invitations.schema import read_record
from shenban.product.identity.models import ActiveSession, IdentityView
from shenban.product.invitations.dispatch import invitation_kind
from shenban.product.organizations.invitations.store import operation_id


def validate_evidence(snapshot: AcceptanceSnapshot, identity: IdentityView, now: datetime) -> None:
    record, evidence = snapshot.record, snapshot.evidence
    expected = FamilyAcceptanceBinding(
        invitation=record.prepared.binding,
        acceptor_id=UUID(identity.user_id),
        identity_provider=identity.identity_provider,
        identity_subject=identity.identity_subject,
        recipient_ref=record.prepared.recipient_ref,
        recipient_identity_hash=record.prepared.recipient_identity_hash,
        prepared_receipt_digest=record.prepared.receipt_digest,
    )
    if (
        evidence.binding != expected
        or evidence.data_origin != record.view.data_origin
        or not evidence.identity_matched
        or not evidence.relationship_verified
        or not record.prepared.prepared_at <= evidence.verified_at <= now < evidence.valid_until
        or evidence.valid_until > record.prepared.valid_until
        or evidence.valid_until > record.view.expires_at
        or snapshot.context.policy.valid_until is None
        or evidence.valid_until > snapshot.context.policy.valid_until
        or (evidence.approved_at is not None and evidence.approved_at > evidence.verified_at)
        or (
            snapshot.context.policy.approved_at is not None
            and snapshot.context.policy.approved_at > evidence.verified_at
        )
        or (
            record.view.data_origin == "real"
            and (evidence.provisional or evidence.approved_at is None or not evidence.approval_ref)
        )
    ):
        raise denied()


def persist(
    connection: sqlite3.Connection,
    snapshot: AcceptanceSnapshot,
    identity: IdentityView,
    submission: AcceptanceSubmission,
    request_id: str,
    now: datetime,
) -> FamilyInvitationAccepted:
    record, evidence = snapshot.record, snapshot.evidence
    view = record.view
    relationship_id = str(uuid4())
    connection.execute(
        "INSERT INTO guardian_children "
        "(relationship_id, guardian_id, child_id, role, status, verification_ref, verified_at, revision, "
        "created_at, updated_at, created_by) VALUES (?, ?, ?, 'co_guardian', 'verified', ?, ?, 1, ?, ?, ?)",
        (
            relationship_id,
            identity.user_id,
            view.child_id,
            evidence.verification_ref,
            evidence.verified_at.timestamp(),
            now.timestamp(),
            now.timestamp(),
            identity.user_id,
        ),
    )
    permission = RelationshipPermissionLimit(
        relationship_id=relationship_id,
        invitation_id=view.invitation_id,
        guardian_id=identity.user_id,
        child_id=view.child_id,
        family_id=view.family_id,
        role="co_guardian",
        actions=view.scopes,
        policy_version=view.policy_version,
        policy_digest=view.policy_digest,
        data_origin=view.data_origin,
        created_at=now,
        updated_at=now,
        created_by=identity.user_id,
    )
    connection.execute(
        "INSERT INTO product_family_relationship_permissions VALUES (?, ?, ?, ?)",
        (relationship_id, view.invitation_id, permission.model_dump_json(by_alias=True), now.timestamp()),
    )
    receipt = FamilyInvitationAccepted(
        invitation_id=view.invitation_id,
        target_id=view.family_id,
        child_id=view.child_id,
        family_id=view.family_id,
        relationship_id=relationship_id,
        accepted_by=identity.user_id,
        accepted_at=now,
        invitation_revision=view.revision + 1,
        relationship_revision=1,
        operation_id=operation_id(submission.key),
        policy_version=view.policy_version,
        policy_digest=view.policy_digest,
        scopes=view.scopes,
        created_at=now,
        updated_at=now,
        created_by=identity.user_id,
        data_origin=view.data_origin,
    )
    connection.execute(
        "INSERT INTO product_family_invitation_acceptances "
        "(invitation_id, relationship_id, actor_id, proof_digest, evidence_json, result_json, accepted_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            view.invitation_id,
            relationship_id,
            identity.user_id,
            evidence.proof_digest,
            evidence.model_dump_json(by_alias=True),
            receipt.model_dump_json(by_alias=True),
            now.timestamp(),
        ),
    )
    changed = connection.execute(
        "UPDATE product_family_invitations SET status = 'accepted', accepted_by = ?, relationship_id = ?, "
        "revision = revision + 1, updated_at = ? WHERE invitation_id = ? AND revision = ? "
        "AND status = 'invited' AND expires_at > ?",
        (identity.user_id, relationship_id, now.timestamp(), view.invitation_id, view.revision, now.timestamp()),
    )
    if changed.rowcount != 1:
        raise ProductError(409, "REVISION_CONFLICT", "家庭邀请已变化，请重新读取当前结果")
    connection.execute(
        "INSERT OR IGNORE INTO identity_roles (user_id, role) VALUES (?, 'guardian')", (identity.user_id,)
    )
    record_events(connection, receipt, request_id, now)
    store_operation(connection, receipt, submission, now)
    return receipt


def commit_acceptance(
    access: ProductAccess,
    authority: FamilyInvitationAuthority,
    session: ActiveSession,
    snapshot: AcceptanceSnapshot,
    submission: AcceptanceSubmission,
    request_id: str,
) -> FamilyInvitationAccepted:
    with connect(access.settings) as connection:
        connection.execute("BEGIN IMMEDIATE")
        now = access.clock()
        identity = access.identities.current_identity(connection, session, now)
        if invitation_kind(connection, snapshot.record.view.invitation_id) != "family":
            raise denied()
        record = read_record(connection, snapshot.record.view.invitation_id)
        recipient(access.settings, identity, record, submission.body.token, now)
        recovered = cached(connection, identity, record, submission, now)
        if recovered is not None:
            return recovered
        ready(record, now)
        inviter, owner = inviter_state(connection, access.settings, access.identities, record, now)
        if (
            record != snapshot.record
            or owner != snapshot.owner
            or identity.verified_at != snapshot.recipient.verified_at
            or inviter.verified_at != snapshot.inviter.verified_at
        ):
            raise ProductError(409, "REVISION_CONFLICT", "邀请或账号核验状态已有变化，请重新核对")
        authorize(authority, inviter, record, owner, snapshot.context)
        now = access.clock()
        identity = access.identities.current_identity(connection, session, now)
        ready(record, now)
        validate_evidence(snapshot, identity, now)
        no_relationship(connection, identity, record.view.child_id)
        return persist(connection, snapshot, identity, submission, request_id, now)
