import hashlib
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, field_validator

from shenban.product.children.models import ConsentPurpose, ConsentView, PolicyDocument
from shenban.product.errors import ApiModel


class CreateConsent(ApiModel):
    purpose: ConsentPurpose
    policy_version: str
    evidence_ref: str
    expires_at: AwareDatetime | None = None

    @field_validator("policy_version", "evidence_ref")
    @classmethod
    def exact_reference(cls, value: str) -> str:
        if (
            not value
            or len(value) > 256
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            raise ValueError("请提供完整且不含首尾空白的版本或验证引用")
        return value

    @field_validator("expires_at")
    @classmethod
    def utc_expiry(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None


class ConsentPolicy(ApiModel):
    available: bool
    purpose: ConsentPurpose
    data_origin: Literal["synthetic", "real"]
    policy_version: str | None = None
    documents: tuple[PolicyDocument, ...] = ()
    provisional: bool = True
    approval_ref: str | None = None
    approved_at: AwareDatetime | None = None
    reason: str | None = None

    @field_validator("approved_at")
    @classmethod
    def utc_approval(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None


class ConsentContext(ConsentPolicy):
    child_id: str
    current_consent: ConsentView | None = None
    current_revision: int


class ConsentPolicySnapshot(ConsentPolicy):
    consent_id: str
    child_id: str


class ConsentSubject(ApiModel):
    child_id: str
    data_origin: Literal["synthetic", "real"]
    relationship_id: str
    relationship_revision: int
    current_consent_id: str | None
    current_revision: int


class ConsentPolicyQuery(ApiModel):
    identity_provider: str
    identity_subject: str
    child_id: str
    purpose: ConsentPurpose


class ConsentVerificationQuery(ConsentPolicyQuery):
    relationship_id: str
    relationship_revision: Annotated[int, Field(strict=True, ge=1)]
    policy_version: str
    policy_digest: str
    current_consent_id: str | None
    current_revision: Annotated[int, Field(strict=True, ge=0)]
    consent_expires_at: AwareDatetime | None
    evidence_ref: str

    @field_validator("consent_expires_at")
    @classmethod
    def utc_expiry(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None


class VerifiedConsentEvidence(ConsentVerificationQuery):
    verified_at: AwareDatetime
    valid_until: AwareDatetime
    data_origin: Literal["synthetic", "real"]
    guardian_confirmed: Annotated[bool, Field(strict=True)]
    speaker_evidence_ref: str | None = None
    speaker_child_id: str | None = None

    @field_validator("verified_at", "valid_until")
    @classmethod
    def utc_verification(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class ConsentOperation(ApiModel):
    operation_id: str
    child_id: str
    status: Literal["completed"] = "completed"
    result: ConsentView


class ConsentCreatedEvent(ApiModel):
    consent_id: str
    purpose: ConsentPurpose
    previous_consent_id: str | None
    current_revision: int


def policy_digest(policy: ConsentPolicy) -> str:
    content = policy.model_dump_json(
        include={"purpose", "data_origin", "policy_version", "documents", "approval_ref", "approved_at", "provisional"},
        by_alias=True,
    )
    return hashlib.sha256(content.encode()).hexdigest()


def evidence_binding(evidence: VerifiedConsentEvidence) -> ConsentVerificationQuery:
    return ConsentVerificationQuery.model_validate(
        evidence.model_dump(include=set(ConsentVerificationQuery.model_fields))
    )


def binding_digest(query: ConsentVerificationQuery) -> str:
    return hashlib.sha256(query.model_dump_json(by_alias=True).encode()).hexdigest()
