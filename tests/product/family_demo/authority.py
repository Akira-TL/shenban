import hmac
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from shenban.product.database import connect, utc_now
from shenban.product.families.invitation_acceptance.guards import no_relationship, ready
from shenban.product.families.invitations.models import (
    CanonicalFamilyRecipient,
    FamilyAcceptanceBinding,
    FamilyAcceptanceQuery,
    FamilyAcceptanceVerification,
    FamilyInvitationAssignment,
    FamilyInvitationBinding,
    FamilyInvitationContext,
    FamilyOwnerBinding,
    FamilyPrepareQuery,
)
from shenban.product.families.invitations.policy import (
    FamilyInvitationAuthority,
    denied,
    family_keys,
    identity_hash,
    policy_digest,
    receipt_payload,
)
from shenban.product.families.invitations.schema import read_record
from shenban.product.grants.ownership import owner_scope
from shenban.product.identity.models import IdentityView, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.organizations.invitations.evidence import proof_digest
from shenban.product.organizations.invitations.models import IssuedInvitationEvidence
from tests.product.family_demo.workspace import Instance, write_private


class LocalProof(IssuedInvitationEvidence):
    policy_version: str
    policy_digest: str


class SyntheticFamilyGateway:
    def __init__(self, instance: Instance) -> None:
        self.manifest = instance.manifest
        self.settings = instance.settings
        self.identities = IdentityStore(self.settings)
        self.authority = FamilyInvitationAuthority(self.settings)
        self.keys = family_keys(self.settings, "synthetic")

    def context(self, db: sqlite3.Connection, owner: FamilyOwnerBinding, now: datetime) -> FamilyInvitationContext:
        if owner != self.manifest.owner:
            raise denied()
        identity = self.identities.identity(db, str(owner.inviter_id), now=now)
        scope = owner_scope(db, self.settings, identity, str(owner.child_id), now)
        family = db.execute(
            "SELECT owner_family_id FROM product_children WHERE child_id = ?", (str(owner.child_id),)
        ).fetchone()
        if (
            scope.data_origin != "synthetic"
            or scope.relationship_id != str(owner.relationship_id)
            or scope.relationship_revision != owner.relationship_revision
            or family is None
            or family[0] != str(owner.family_id)
        ):
            raise denied()
        context = FamilyInvitationContext(
            binding=owner, policy=self.manifest.policy, assignable_actions=("child.read",)
        )
        self.authority.validate_context(identity, owner, context, now)
        return context

    def recipient(self, db: sqlite3.Connection, user_id: UUID, now: datetime) -> IdentityView:
        if user_id != self.manifest.recipient_id:
            raise denied()
        recipient = self.identities.identity(db, str(user_id), now=now)
        if (
            recipient.identity_provider != "local_research"
            or recipient.identity_subject != str(user_id)
            or (recipient.roles != (Role.GUARDIAN,))
        ):
            raise denied()
        return recipient

    def check_invitation(self, db: sqlite3.Connection, binding: FamilyInvitationBinding, now: datetime) -> None:
        context = self.context(db, binding.owner, now)
        owner = binding.owner
        contact_hash = self.keys.recipient(
            str(owner.family_id), f"family-contact-v1\0{owner.child_id}\0{self.manifest.contact}"
        )
        if (
            binding.invitation_revision != 1
            or binding.policy_version != context.policy.policy_version
            or binding.policy_digest != policy_digest(context.policy)
            or not hmac.compare_digest(binding.invitee_identity_hash, contact_hash)
        ):
            raise denied()
        self.authority.authorize(
            self.identities.identity(db, str(owner.inviter_id), now=now),
            owner,
            context,
            FamilyInvitationAssignment(role=binding.role, expires_at=binding.expires_at),
        )

    def prepare(self, db: sqlite3.Connection, query: FamilyPrepareQuery, now: datetime) -> CanonicalFamilyRecipient:
        binding = query.binding
        self.check_invitation(db, binding, now)
        recipient = self.recipient(db, self.manifest.recipient_id, now)
        if query.invitee_contact != self.manifest.contact or not hmac.compare_digest(
            query.request_digest, self.keys.request(binding.model_dump_json(by_alias=True))
        ):
            raise denied()
        return CanonicalFamilyRecipient(
            binding=binding,
            request_digest=query.request_digest,
            recipient_ref=f"synthetic-recipient:{binding.invitation_id}",
            identity_provider=recipient.identity_provider,
            identity_subject=recipient.identity_subject,
            prepared_at=now,
            valid_until=binding.expires_at,
        )

    def acceptance(
        self, db: sqlite3.Connection, invitation_id: UUID, user_id: UUID, now: datetime
    ) -> tuple[FamilyAcceptanceBinding, datetime]:
        recipient = self.recipient(db, user_id, now)
        record = read_record(
            db,
            str(invitation_id),
            child_id=str(self.manifest.owner.child_id),
            actor_id=str(self.manifest.owner.inviter_id),
        )
        prepared = record.prepared
        binding = prepared.binding
        self.check_invitation(db, binding, now)
        ready(record, now)
        no_relationship(db, recipient, record.view.child_id)
        if (
            record.view.scopes != ("child.read",)
            or record.view.accepted_by is not None
            or record.view.relationship_id is not None
            or not prepared.prepared_at <= now < prepared.valid_until <= binding.expires_at
            or prepared.request_digest != self.keys.request(binding.model_dump_json(by_alias=True))
            or prepared.receipt_digest != self.keys.request(receipt_payload(prepared).model_dump_json(by_alias=True))
            or prepared.recipient_ref != f"synthetic-recipient:{invitation_id}"
            or prepared.recipient_identity_hash
            != identity_hash(self.keys, binding.owner, recipient.identity_provider, recipient.identity_subject)
        ):
            raise denied()
        return FamilyAcceptanceBinding(
            invitation=binding,
            acceptor_id=user_id,
            identity_provider=recipient.identity_provider,
            identity_subject=recipient.identity_subject,
            recipient_ref=prepared.recipient_ref,
            recipient_identity_hash=prepared.recipient_identity_hash,
            prepared_receipt_digest=prepared.receipt_digest,
        ), prepared.valid_until

    def proof_reference(self, binding: FamilyAcceptanceBinding, verification_ref: str) -> str:
        digest = self.keys.request(
            f"family-demo-proof-v1\0{verification_ref}\0{binding.model_dump_json(by_alias=True)}"
        )
        return f"synthetic-family-{digest}"

    def issue(self, db: sqlite3.Connection, invitation_id: UUID, user_id: UUID, now: datetime) -> LocalProof:
        binding, deadline = self.acceptance(db, invitation_id, user_id, now)
        payload = binding.model_dump_json(by_alias=True)
        row = db.execute(
            "SELECT binding_json, verification_ref, valid_until FROM demo_family_proofs WHERE invitation_id = ?",
            (str(invitation_id),),
        ).fetchone()
        if row is not None and row[2] > now.timestamp():
            if row[0] != payload:
                raise denied()
            verification_ref, until = str(row[1]), datetime.fromtimestamp(row[2], UTC)
        else:
            verification_ref = f"synthetic-family-verification:{uuid4()}"
            until = min(deadline, now + timedelta(minutes=15))
            digest = proof_digest(self.proof_reference(binding, verification_ref))
            db.execute(
                "INSERT OR REPLACE INTO demo_family_proofs VALUES (?, ?, ?, ?, ?, ?)",
                (str(invitation_id), payload, digest, verification_ref, now.timestamp(), until.timestamp()),
            )
        return LocalProof(
            invitation_id=str(invitation_id),
            user_id=str(user_id),
            data_origin="synthetic",
            identity_proof_ref=self.proof_reference(binding, verification_ref),
            valid_until=until,
            policy_version=binding.invitation.policy_version,
            policy_digest=binding.invitation.policy_digest,
        )

    def verify(
        self, db: sqlite3.Connection, query: FamilyAcceptanceQuery, now: datetime
    ) -> FamilyAcceptanceVerification:
        invitation_id = query.binding.invitation.invitation_id
        expected, deadline = self.acceptance(db, invitation_id, query.binding.acceptor_id, now)
        row = db.execute(
            "SELECT binding_json, verification_ref, issued_at, valid_until FROM demo_family_proofs "
            "WHERE invitation_id = ? AND proof_digest = ?",
            (str(invitation_id), proof_digest(query.identity_proof_ref)),
        ).fetchone()
        if (
            query.binding != expected
            or row is None
            or expected.model_dump_json(by_alias=True) != row[0]
            or not row[2] <= now.timestamp() < row[3] <= deadline.timestamp()
        ):
            raise denied()
        return FamilyAcceptanceVerification(
            binding=expected,
            identity_proof_ref=query.identity_proof_ref,
            data_origin="synthetic",
            identity_matched=True,
            relationship_verified=True,
            verification_ref=row[1],
            verified_at=datetime.fromtimestamp(row[2], UTC),
            valid_until=datetime.fromtimestamp(row[3], UTC),
            provisional=True,
        )


def issue_proof(instance: Instance, invitation_id: UUID, user_id: UUID) -> Path:
    gateway = SyntheticFamilyGateway(instance)
    with connect(instance.settings) as db:
        db.execute("BEGIN IMMEDIATE")
        proof = gateway.issue(db, invitation_id, user_id, utc_now())
    path = instance.directory / "private" / f"proof-{invitation_id}.json"
    write_private(path, proof.model_dump_json(by_alias=True, indent=2))
    return path
