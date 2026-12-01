from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, field_validator

from shenban.product.errors import ApiModel, ProductError
from shenban.product.families.invitations.models import (
    DataOrigin,
    Digest,
    FamilyBoundaryModel,
    FamilyRole,
    FamilyRoleRule,
    Instant,
    PreparedFamilyInvitee,
    Reference,
    Revision,
)
from shenban.product.organizations.invitations.models import clean_text

FamilyInvitationStatus = Literal["invited", "accepted", "expired", "revoked"]
FamilyInvitationEffectiveStatus = FamilyInvitationStatus | Literal["blocked"]


class CreateFamilyInvitation(FamilyBoundaryModel):
    child_id: UUID
    invitee_contact: Annotated[Reference, Field(repr=False)]
    name: Annotated[str, Field(min_length=1, max_length=30)]
    role: FamilyRole
    expires_at: Instant
    policy_version: Reference
    policy_digest: Digest

    @field_validator("name", mode="before")
    @classmethod
    def normalized_text(cls, value: object) -> str:
        return clean_text(value)

    @field_validator("invitee_contact", mode="before")
    @classmethod
    def normalized_contact(cls, value: object) -> str:
        result = clean_text(value)
        if result.startswith("local_research:"):
            return f"local_research:{UUID(result.removeprefix('local_research:'))}"
        return result


class FamilyInvitationView(FamilyBoundaryModel):
    invitation_id: str
    child_id: str
    family_id: str
    inviter_id: str
    name: str
    role: FamilyRole
    scopes: tuple[str, ...]
    expires_at: Instant
    status: FamilyInvitationStatus
    effective_status: FamilyInvitationEffectiveStatus
    revision: Revision
    policy_version: str
    policy_digest: Digest
    accepted_by: str | None = None
    relationship_id: str | None = None
    created_at: Instant
    updated_at: Instant
    created_by: str
    data_origin: DataOrigin


class CreatedFamilyInvitation(FamilyInvitationView):
    acceptance_path: Annotated[str | None, Field(repr=False)] = None
    delivery_status: Literal["not_sent"] = "not_sent"


class _StoredInvitationSnapshot(FamilyInvitationView):
    created_by: str = ""
    policy_digest: str = ""


def operation_view(payload: str, creator_id: str, policy_hash: str) -> FamilyInvitationView:
    try:
        stored = _StoredInvitationSnapshot.model_validate_json(payload)
        if (stored.created_by and stored.created_by != creator_id) or (
            stored.policy_digest and stored.policy_digest != policy_hash
        ):
            raise ValueError
        return FamilyInvitationView(
            **stored.model_dump(exclude={"created_by", "policy_digest"}),
            created_by=creator_id,
            policy_digest=policy_hash,
        )
    except ValueError:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭邀请原操作创建事实无法核对，请重新读取") from None


class FamilyInvitationOperation(FamilyBoundaryModel):
    operation_id: str
    child_id: str
    status: Literal["completed"] = "completed"
    result: FamilyInvitationView


class FamilyInvitationContextView(FamilyBoundaryModel):
    child_id: str
    family_id: str
    guardian_id: str
    relationship_id: str
    relationship_revision: Revision
    timezone: str | None
    data_origin: DataOrigin
    available: bool
    policy_version: str | None = None
    policy_digest: Digest | None = None
    valid_until: Instant | None = None
    provisional: bool | None = None
    rules: tuple[FamilyRoleRule, ...] = ()
    reason: str | None = None


class FamilyInvitationFilters(FamilyBoundaryModel):
    q: Annotated[str, Field(max_length=100)] = ""
    role: FamilyRole | None = None
    status: FamilyInvitationStatus | None = None

    @field_validator("q")
    @classmethod
    def normalized_query(cls, value: str) -> str:
        return clean_text(value) if value.strip() else ""


class FamilyInvitationCursor(FamilyBoundaryModel):
    created_at: Instant
    invitation_id: UUID


class FamilyInvitationEvent(ApiModel):
    invitation_id: str
    child_id: str
    family_id: str
    inviter_id: str
    status: FamilyInvitationStatus
    revision: int


@dataclass(frozen=True)
class FamilyInvitationRecord:
    view: FamilyInvitationView
    prepared: PreparedFamilyInvitee
    token_digest: str


@dataclass(frozen=True)
class FamilyInvitationCreation:
    result: CreatedFamilyInvitation
    operation_id: str


@dataclass(frozen=True)
class FamilyInvitationPage:
    invitations: tuple[FamilyInvitationView, ...]
    next_cursor: str | None


def current_view(record: FamilyInvitationRecord, now: datetime, binding_matches: bool) -> FamilyInvitationView:
    view = record.view
    if view.status == "invited" and view.expires_at <= now:
        return view.model_copy(update={"status": "expired", "effective_status": "expired"})
    if view.status == "invited" and (
        not binding_matches
        or record.prepared.valid_until <= now
        or view.revision != record.prepared.binding.invitation_revision
    ):
        return view.model_copy(update={"effective_status": "blocked"})
    return view
