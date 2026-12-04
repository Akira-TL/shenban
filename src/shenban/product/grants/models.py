from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, field_validator, model_validator

from shenban.product.children.models import ConsentPurpose
from shenban.product.errors import ApiModel
from shenban.product.identity.models import Role

SubjectType = Literal["person", "organization"]
GrantScope = Literal["report.read", "plan.read", "plan.write", "progress.read", "audio.read", "assessment.write"]
GrantStatus = Literal["configured", "active", "revoked", "expired"]
EffectiveGrantStatus = GrantStatus | Literal["blocked"]
DataOrigin = Literal["synthetic", "real"]


class GrantSubject(ApiModel):
    subject_type: SubjectType
    subject_id: str
    display_name: str
    org_id: str
    organization_name: str
    role: Role | None = None
    membership_id: str | None = None
    membership_revision: int | None = None


class GrantRoleRule(ApiModel):
    role: Role
    scopes: tuple[GrantScope, ...]


class GrantPolicy(ApiModel):
    available: StrictBool
    subject: GrantSubject
    data_origin: DataOrigin
    policy_version: str | None = None
    provisional: StrictBool = True
    approval_ref: str | None = None
    approved_at: AwareDatetime | None = None
    valid_until: AwareDatetime | None = None
    scopes: tuple[GrantScope, ...] = ()
    purposes: tuple[ConsentPurpose, ...] = ()
    roles: tuple[GrantRoleRule, ...] = ()
    reason: str | None = None

    @field_validator("policy_version", "approval_ref")
    @classmethod
    def exact_reference(cls, value: str | None) -> str | None:
        if value is not None and (
            not value
            or len(value) > 256
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            raise ValueError("请提供准确、非空的政策版本或批准引用")
        return value


class GrantPolicyQuery(ApiModel):
    identity_provider: str
    identity_subject: str
    child_id: UUID
    relationship_id: UUID
    relationship_revision: StrictInt
    subject_type: SubjectType
    subject_id: UUID
    org_id: UUID | None = None


class VerifiedGrantPolicy(ApiModel):
    binding: GrantPolicyQuery
    policy: GrantPolicy


class PurposeConsent(ApiModel):
    purpose: ConsentPurpose
    consent_id: str
    policy_version: str


class GrantConfiguration(ApiModel):
    scopes: tuple[GrantScope, ...]
    purposes: tuple[ConsentPurpose, ...]
    consent_id: str
    purpose_consents: tuple[PurposeConsent, ...]
    expires_at: AwareDatetime
    org_id: str


def narrowed(before: GrantConfiguration | None, after: GrantConfiguration | None) -> GrantConfiguration | None:
    if before is None or after is None or before.org_id != after.org_id or before.consent_id != after.consent_id:
        return None
    scopes = tuple(scope for scope in before.scopes if scope in after.scopes)
    consents = tuple(
        item
        for item in before.purpose_consents
        if item.purpose in before.purposes and item.purpose in after.purposes and item in after.purpose_consents
    )
    if not scopes or not any(item.purpose == "service" and item.consent_id == before.consent_id for item in consents):
        return None
    return GrantConfiguration(
        scopes=scopes,
        purposes=tuple(item.purpose for item in consents),
        consent_id=before.consent_id,
        purpose_consents=consents,
        expires_at=min(before.expires_at, after.expires_at),
        org_id=before.org_id,
    )


class SaveGrant(ApiModel):
    subject_type: SubjectType
    scopes: Annotated[tuple[GrantScope, ...], Field(min_length=1, max_length=6)]
    purposes: Annotated[tuple[ConsentPurpose, ...], Field(min_length=1, max_length=4)]
    consent_id: UUID
    expires_at: AwareDatetime
    status: Literal["configured", "active", "revoked"]
    expected_revision: Annotated[StrictInt, Field(ge=0)]
    org_id: UUID | None = None
    confirm_plan_write: StrictBool = False
    confirm_assessment_write: StrictBool = False

    @field_validator("scopes", "purposes")
    @classmethod
    def unique_values(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(values)) != len(values):
            raise ValueError("请勿重复选择范围或用途")
        return tuple(sorted(values))

    @field_validator("expires_at")
    @classmethod
    def as_utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def service_required(self) -> "SaveGrant":
        if "service" not in self.purposes:
            raise ValueError("协同授权需要基础服务用途")
        return self


class GrantRecord(ApiModel):
    grant_id: str
    child_id: str
    guardian_id: str
    relationship_id: str
    subject_type: SubjectType
    subject_id: str
    configuration: GrantConfiguration
    authorization: GrantConfiguration | None = None
    subject: GrantSubject
    policy: GrantPolicy
    status: GrantStatus
    revision: Annotated[int, Field(ge=1)]
    grant_version: Annotated[int, Field(ge=1)]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    data_origin: DataOrigin


class GrantView(GrantConfiguration):
    grant_id: str
    child_id: str
    guardian_id: str
    subject_type: SubjectType
    subject_id: str
    subject: GrantSubject
    authorization: GrantConfiguration | None = None
    status: GrantStatus
    effective_status: EffectiveGrantStatus
    effective_purposes: tuple[ConsentPurpose, ...] = ()
    effective_scopes: tuple[GrantScope, ...] = ()
    needs_confirmation: bool
    revision: int
    grant_version: int
    revocation_event_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    policy_version: str | None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    data_origin: DataOrigin


class GrantContext(ApiModel):
    policy: GrantPolicy
    current_grant: GrantView | None = None


class GrantManagementContext(ApiModel):
    child_id: str
    guardian_id: str
    relationship_id: str
    relationship_revision: Annotated[StrictInt, Field(ge=1)]
    relationship_role: Literal["primary"]
    relationship_verified: Literal[True]
    timezone: str
    data_origin: DataOrigin


class GrantOperation(ApiModel):
    operation_id: str
    child_id: str
    status: Literal["completed"] = "completed"
    result: GrantView
