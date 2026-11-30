import hashlib
import unicodedata
from datetime import date
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator

from shenban.product.errors import ApiModel

ConsentPurpose = Literal["service", "recognition_adaptation", "voice_synthesis", "model_improvement"]


class Gender(StrEnum):
    BOY = "boy"
    GIRL = "girl"
    UNDISCLOSED = "undisclosed"


class ProfileRules(ApiModel):
    nickname_limit: int = 12
    min_age: int = 1
    max_age: int = 17
    timezone: str = "Asia/Shanghai"
    provisional: bool = True
    allow_last_archive: bool = False


class PolicyDocument(ApiModel):
    document_id: str
    title: str
    text: str


class OnboardingContext(ApiModel):
    available: bool
    data_origin: Literal["synthetic", "real"]
    rules: ProfileRules
    documents: tuple[PolicyDocument, ...] = ()
    policy_version: str | None = None
    reason: str | None = None
    approval_ref: str | None = None
    approved_at: AwareDatetime | None = None
    photo_staging_allowed: bool = False


class ChildProfile(ApiModel):
    nickname: str
    birth_date: date | None = None
    age_years: Annotated[int | None, Field(strict=True)] = None
    gender: Gender = Gender.UNDISCLOSED
    avatar_asset_id: str | None = None

    @field_validator("nickname")
    @classmethod
    def normalized_nickname(cls, value: str) -> str:
        return unicodedata.normalize("NFC", value.strip())


def profile_digest(profile: ChildProfile) -> str:
    payload = profile.model_dump_json(include={"nickname", "birth_date", "age_years", "gender"}, by_alias=True)
    return hashlib.sha256(payload.encode()).hexdigest()


class PrepareConsentRequest(ApiModel):
    operation_id: UUID
    profile: ChildProfile
    verification_ref: str
    policy_version: str
    service: Annotated[bool, Field(strict=True)]
    model_improvement: Annotated[bool, Field(strict=True)] = False


class PreparedConsentView(ApiModel):
    consent_id: str
    operation_id: str
    expires_at: AwareDatetime
    status: Literal["prepared"] = "prepared"


class CreateChildRequest(ChildProfile):
    verification_ref: str
    consent_id: str


class OnboardingOperation(ApiModel):
    operation_id: str
    status: Literal["prepared", "completed", "expired"]
    child_id: str | None = None


class VerificationQuery(ApiModel):
    identity_provider: str
    identity_subject: str
    verification_ref: str
    profile_digest: str
    policy_version: str


class VerifiedEvidence(ApiModel):
    verification_ref: str
    identity_provider: str
    identity_subject: str
    profile_digest: str
    policy_version: str
    verified_at: AwareDatetime
    expires_at: AwareDatetime
    evidence_ref: str
    data_origin: Literal["synthetic", "real"]


class ConsentView(ApiModel):
    consent_id: str
    child_id: str
    guardian_id: str
    purpose: ConsentPurpose
    policy_version: str
    evidence_ref: str
    granted_at: AwareDatetime
    expires_at: AwareDatetime | None = None
    revoked_at: AwareDatetime | None = None
    revision: int
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: str
    data_origin: Literal["synthetic", "real"]


class ChildView(ApiModel):
    child_id: str
    owner_family_id: str
    nickname: str
    birth_date: date | None
    age_years: int | None
    gender: Gender
    avatar_asset_id: str | None
    status: Literal["active", "archived"]
    revision: int
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: str
    data_origin: Literal["synthetic", "real"]
    capabilities: tuple[str, ...] = ()
