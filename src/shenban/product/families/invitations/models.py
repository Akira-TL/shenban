import unicodedata
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, ConfigDict, Field, StrictBool, StrictInt, field_validator

from shenban.product.errors import ApiModel
from shenban.product.organizations.invitations.models import action_set, as_utc

DataOrigin = Literal["synthetic", "real"]
FamilyRole = Literal["co_guardian"]


def exact_reference(value: str) -> str:
    if value != value.strip() or any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError("绑定引用必须准确且不含控制字符")
    return value


Reference = Annotated[str, Field(strict=True, min_length=1, max_length=256), AfterValidator(exact_reference)]
Digest = Annotated[str, Field(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
Revision = Annotated[StrictInt, Field(ge=1)]
Instant = Annotated[AwareDatetime, AfterValidator(as_utc)]


class FamilyBoundaryModel(ApiModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class FamilyOwnerBinding(FamilyBoundaryModel):
    inviter_id: UUID
    identity_provider: Reference
    identity_subject: Annotated[Reference, Field(repr=False)]
    child_id: UUID
    family_id: UUID
    relationship_id: UUID
    relationship_revision: Revision
    relationship_role: Literal["primary"]
    relationship_verified: Literal[True]
    data_origin: DataOrigin


class FamilyRoleRule(FamilyBoundaryModel):
    role: FamilyRole
    actions: tuple[str, ...]
    maximum_duration_seconds: Annotated[StrictInt, Field(gt=0)]

    @field_validator("actions")
    @classmethod
    def explicit_actions(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        values = action_set(values)
        if "audio.read" in values:
            raise ValueError("家庭邀请不能授予原始音频访问范围")
        return values


class FamilyInvitationPolicy(FamilyBoundaryModel):
    available: StrictBool
    data_origin: DataOrigin
    policy_version: Reference | None = None
    provisional: StrictBool = True
    approval_ref: Reference | None = None
    approved_at: Instant | None = None
    valid_until: Instant | None = None
    rules: tuple[FamilyRoleRule, ...] = ()


class FamilyInvitationContext(FamilyBoundaryModel):
    binding: FamilyOwnerBinding
    policy: FamilyInvitationPolicy
    assignable_actions: tuple[str, ...]

    @field_validator("assignable_actions")
    @classmethod
    def explicit_actions(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return action_set(values)


class FamilyInvitationAssignment(FamilyBoundaryModel):
    role: FamilyRole
    expires_at: Instant


class FamilyInvitationBinding(FamilyBoundaryModel):
    owner: FamilyOwnerBinding
    invitation_id: UUID
    invitation_revision: Revision
    invitee_identity_hash: Digest
    role: FamilyRole
    expires_at: Instant
    policy_version: Reference
    policy_digest: Digest


class FamilyPrepareQuery(FamilyBoundaryModel):
    binding: FamilyInvitationBinding
    invitee_contact: Annotated[Reference, Field(repr=False)]
    request_digest: Digest


class CanonicalFamilyRecipient(FamilyBoundaryModel):
    binding: FamilyInvitationBinding
    request_digest: Digest
    recipient_ref: Annotated[Reference, Field(repr=False)]
    identity_provider: Reference
    identity_subject: Annotated[Reference, Field(repr=False)]
    prepared_at: Instant
    valid_until: Instant


class FamilyRecipientReceipt(FamilyBoundaryModel):
    binding: FamilyInvitationBinding
    request_digest: Digest
    recipient_ref: Annotated[Reference, Field(repr=False)]
    recipient_identity_hash: Digest
    prepared_at: Instant
    valid_until: Instant


class PreparedFamilyInvitee(FamilyRecipientReceipt):
    receipt_digest: Digest


class FamilyAcceptanceBinding(FamilyBoundaryModel):
    invitation: FamilyInvitationBinding
    acceptor_id: UUID
    identity_provider: Reference
    identity_subject: Annotated[Reference, Field(repr=False)]
    recipient_ref: Annotated[Reference, Field(repr=False)]
    recipient_identity_hash: Digest
    prepared_receipt_digest: Digest


class FamilyAcceptanceQuery(FamilyBoundaryModel):
    binding: FamilyAcceptanceBinding
    identity_proof_ref: Annotated[Reference, Field(repr=False)]


class FamilyAcceptanceVerification(FamilyAcceptanceQuery):
    data_origin: DataOrigin
    identity_matched: StrictBool
    relationship_verified: StrictBool
    verification_ref: Annotated[Reference, Field(repr=False)]
    verified_at: Instant
    valid_until: Instant
    provisional: StrictBool = True
    approval_ref: Reference | None = None
    approved_at: Instant | None = None


class FamilyAcceptanceEvidence(FamilyBoundaryModel):
    binding: FamilyAcceptanceBinding
    proof_digest: Digest
    data_origin: DataOrigin
    identity_matched: Literal[True]
    relationship_verified: Literal[True]
    verification_ref: Annotated[Reference, Field(repr=False)]
    verified_at: Instant
    valid_until: Instant
    provisional: StrictBool
    approval_ref: Reference | None
    approved_at: Instant | None
