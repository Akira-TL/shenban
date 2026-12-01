from dataclasses import dataclass, field
from typing import Literal

from shenban.product.families.invitations.models import (
    DataOrigin,
    Digest,
    FamilyAcceptanceEvidence,
    FamilyBoundaryModel,
    FamilyInvitationContext,
    FamilyOwnerBinding,
    Instant,
    Reference,
    Revision,
)
from shenban.product.families.invitations.resources import FamilyInvitationRecord
from shenban.product.identity.models import IdentityView
from shenban.product.organizations.invitations.models import AcceptInvitation


class FamilyInvitationAccepted(FamilyBoundaryModel):
    invitation_id: str
    target_type: Literal["family"] = "family"
    target_id: str
    child_id: str
    family_id: str
    relationship_id: str
    accepted_by: str
    status: Literal["accepted"] = "accepted"
    accepted_at: Instant
    invitation_revision: Revision
    relationship_revision: Revision
    operation_id: str
    policy_version: Reference
    policy_digest: Digest
    scopes: tuple[str, ...]
    created_at: Instant
    updated_at: Instant
    created_by: str
    data_origin: DataOrigin


class RelationshipPermissionLimit(FamilyBoundaryModel):
    relationship_id: str
    invitation_id: str
    guardian_id: str
    child_id: str
    family_id: str
    role: Literal["co_guardian"]
    actions: tuple[str, ...]
    policy_version: Reference
    policy_digest: Digest
    data_origin: DataOrigin
    created_at: Instant
    updated_at: Instant
    created_by: str


class FamilyAcceptanceEvent(FamilyBoundaryModel):
    invitation_id: str
    relationship_id: str
    child_id: str
    family_id: str
    accepted_by: str
    revision: int


@dataclass(frozen=True)
class AcceptanceSubmission:
    key: str = field(repr=False)
    key_digest: str
    request_digest: str
    body: AcceptInvitation = field(repr=False)


@dataclass(frozen=True)
class AcceptanceSnapshot:
    record: FamilyInvitationRecord = field(repr=False)
    recipient: IdentityView = field(repr=False)
    inviter: IdentityView = field(repr=False)
    owner: FamilyOwnerBinding = field(repr=False)
    context: FamilyInvitationContext = field(repr=False)
    evidence: FamilyAcceptanceEvidence = field(repr=False)
