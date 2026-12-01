import unicodedata
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, field_validator

from shenban.product.errors import ApiModel
from shenban.product.organizations.members.models import MemberRole

DataOrigin = Literal["synthetic", "real"]
InvitationStatus = Literal["invited", "accepted", "expired", "revoked"]


def clean_text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("内容必须为文本")
    result = unicodedata.normalize("NFC", value.strip())
    if not result or any(unicodedata.category(char).startswith("C") for char in result):
        raise ValueError("内容不能为空或含控制字符")
    return result


def action_set(values: tuple[str, ...]) -> tuple[str, ...]:
    cleaned = tuple(clean_text(value) for value in values)
    if any("*" in value for value in cleaned):
        raise ValueError("动作必须逐项明确，不能包含通配符")
    return tuple(sorted(set(cleaned)))


def as_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except (OverflowError, ValueError):
        raise ValueError("时间超出支持范围") from None


class CreateMemberInvitation(ApiModel):
    invitee_contact: Annotated[str, Field(min_length=1, max_length=256, repr=False)]
    name: Annotated[str, Field(min_length=1, max_length=30)]
    role: MemberRole
    resource_ids: Annotated[tuple[UUID, ...], Field(min_length=1)]
    actions: tuple[str, ...]
    expires_at: AwareDatetime

    @field_validator("name", mode="before")
    @classmethod
    def normalized_text(cls, value: object) -> str:
        return clean_text(value)

    @field_validator("invitee_contact", mode="before")
    @classmethod
    def normalized_contact(cls, value: object) -> str:
        contact = clean_text(value)
        if contact.startswith("local_research:"):
            return f"local_research:{UUID(contact.removeprefix('local_research:'))}"
        return contact

    @field_validator("resource_ids")
    @classmethod
    def resources(cls, value: tuple[UUID, ...]) -> tuple[UUID, ...]:
        return tuple(sorted(set(value), key=str))

    @field_validator("actions")
    @classmethod
    def normalized_actions(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return action_set(value)

    @field_validator("expires_at")
    @classmethod
    def utc_expiry(cls, value: datetime) -> datetime:
        return as_utc(value)


class AssignmentRule(ApiModel):
    role: MemberRole
    actions: tuple[str, ...]
    maximum_duration_seconds: Annotated[StrictInt | None, Field(gt=0)]

    @field_validator("actions")
    @classmethod
    def normalized_actions(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return action_set(value)


class MemberPolicy(ApiModel):
    available: StrictBool
    org_id: UUID
    data_origin: DataOrigin
    policy_version: str | None = None
    provisional: StrictBool = True
    approval_ref: str | None = None
    approved_at: AwareDatetime | None = None
    invitation_lifetime_seconds: Annotated[StrictInt | None, Field(gt=0)]
    rules: tuple[AssignmentRule, ...] = ()
    reason: str | None = None

    @field_validator("policy_version", "approval_ref")
    @classmethod
    def exact_reference(cls, value: str | None) -> str | None:
        if value is not None and clean_text(value) != value:
            raise ValueError("政策引用必须为非空且不含额外空白的准确标识")
        return value

    @field_validator("approved_at")
    @classmethod
    def utc_approval(cls, value: datetime | None) -> datetime | None:
        return as_utc(value) if value is not None else None


class MemberInvitationContext(ApiModel):
    org_id: UUID
    membership_id: UUID
    membership_revision: Annotated[StrictInt, Field(ge=1)]
    policy: MemberPolicy
    resource_ids: tuple[UUID, ...] = ()


class MemberPolicyQuery(ApiModel):
    identity_provider: str
    identity_subject: str
    org_id: UUID
    membership_id: UUID
    membership_revision: StrictInt


class PrepareInviteeQuery(MemberPolicyQuery):
    invitee_contact: Annotated[str, Field(repr=False)]
    invitee_identity_hash: str
    policy_version: str
    request_digest: str


class PreparedInvitee(ApiModel):
    org_id: UUID
    invitee_identity_hash: str
    recipient_ref: Annotated[str, Field(min_length=1, max_length=256)]
    data_origin: DataOrigin

    @field_validator("recipient_ref")
    @classmethod
    def exact_reference(cls, value: str) -> str:
        if clean_text(value) != value:
            raise ValueError("收件引用必须为准确的非空标识")
        return value


class MemberInvitation(ApiModel):
    invitation_id: str
    inviter_id: str
    invitee_identity_hash: str
    target_type: Literal["organization"] = "organization"
    target_id: str
    name: str
    role: MemberRole
    scopes: tuple[str, ...]
    resource_ids: tuple[str, ...]
    expires_at: AwareDatetime
    member_expires_at: AwareDatetime
    accepted_by: str | None = None
    membership_id: str | None = None
    status: InvitationStatus
    revision: int = Field(ge=1)
    policy_version: str
    created_at: AwareDatetime
    updated_at: AwareDatetime
    data_origin: DataOrigin


class CreatedMemberInvitation(MemberInvitation):
    acceptance_path: Annotated[str | None, Field(repr=False)] = None
    delivery_status: Literal["not_sent", "delivered", "unknown"] = "not_sent"


class MemberInvitationOperation(ApiModel):
    operation_id: str
    org_id: str
    status: Literal["completed"] = "completed"
    result: MemberInvitation


class AcceptInvitation(ApiModel):
    token: Annotated[str, Field(min_length=32, max_length=128, pattern=r"^[A-Za-z0-9_-]+$", repr=False)]
    identity_proof_ref: Annotated[str, Field(min_length=1, max_length=256, repr=False)]

    @field_validator("identity_proof_ref")
    @classmethod
    def proof_reference(cls, value: str) -> str:
        if clean_text(value) != value:
            raise ValueError("身份核验引用必须为准确的非空标识")
        return value


class InvitationAcceptanceBinding(ApiModel):
    identity_provider: str
    identity_subject: str
    invitation_id: UUID
    org_id: UUID
    invitation_revision: StrictInt
    invitee_identity_hash: str
    recipient_ref: str
    policy_version: str
    policy_digest: str


class InvitationAcceptanceQuery(InvitationAcceptanceBinding):
    identity_proof_ref: Annotated[str, Field(repr=False)]


class VerifiedInvitationEvidence(InvitationAcceptanceQuery):
    data_origin: DataOrigin
    identity_matched: StrictBool
    verification_ref: Annotated[str, Field(min_length=1, max_length=256)]
    verified_at: AwareDatetime
    valid_until: AwareDatetime

    @field_validator("verification_ref")
    @classmethod
    def exact_reference(cls, value: str) -> str:
        if clean_text(value) != value:
            raise ValueError("核验回执引用必须为准确的非空标识")
        return value


class StoredInvitationEvidence(InvitationAcceptanceBinding):
    proof_digest: str
    user_id: str
    data_origin: DataOrigin
    identity_matched: StrictBool
    verification_ref: str
    verified_at: AwareDatetime
    valid_until: AwareDatetime


class IssuedInvitationEvidence(ApiModel):
    invitation_id: str
    user_id: str
    identity_proof_ref: Annotated[str, Field(repr=False)]
    valid_until: AwareDatetime
    data_origin: Literal["synthetic"] = "synthetic"


class InvitationAssignment(ApiModel):
    role: MemberRole
    resource_ids: tuple[UUID, ...]
    actions: tuple[str, ...]
    expires_at: AwareDatetime


class InvitationAccepted(ApiModel):
    invitation_id: str
    membership_id: str
    target_type: Literal["organization"] = "organization"
    target_id: str
    accepted_by: str
    status: Literal["accepted"] = "accepted"
    accepted_at: AwareDatetime
    operation_id: str
    invitation_revision: Annotated[StrictInt, Field(ge=1)]
    data_origin: DataOrigin


class RevokeInvitation(ApiModel):
    reason: Annotated[str, Field(min_length=1, max_length=2000)]
    expected_revision: Annotated[StrictInt, Field(ge=1)]

    @field_validator("reason")
    @classmethod
    def normalized_reason(cls, value: str) -> str:
        return clean_text(value)
