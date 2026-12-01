from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, Field, StrictInt, TypeAdapter, field_validator, model_validator

from shenban.product.errors import ApiModel
from shenban.product.identity.models import IdentityView, MembershipView
from shenban.product.organizations.invitations.models import DataOrigin, InvitationAssignment, action_set, as_utc
from shenban.product.organizations.members.models import MemberRole, MemberStatus, MemberView


class PatchMember(ApiModel):
    model_config = ConfigDict(populate_by_name=False, validate_by_name=False)

    expected_revision: Annotated[StrictInt, Field(gt=0)]
    role: MemberRole | None = None
    resource_ids: tuple[UUID, ...] | None = None
    actions: tuple[str, ...] | None = None
    expires_at: AwareDatetime | None = None
    status: Literal["active", "suspended"] | None = None

    @field_validator("resource_ids")
    @classmethod
    def resources(cls, value: tuple[UUID, ...] | None) -> tuple[UUID, ...] | None:
        return tuple(sorted(set(value), key=str)) if value is not None else None

    @field_validator("actions")
    @classmethod
    def normalized_actions(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        return action_set(value) if value is not None else None

    @field_validator("expires_at")
    @classmethod
    def utc_expiry(cls, value: datetime | None) -> datetime | None:
        return as_utc(value) if value is not None else None

    @model_validator(mode="after")
    def nonempty_patch(self) -> Self:
        fields = self.model_fields_set - {"expected_revision"}
        if not fields or any(getattr(self, field) is None for field in fields):
            raise ValueError("请提供至少一个非空修改字段")
        return self


class MemberPermissions(InvitationAssignment):
    status: MemberStatus
    revision: Annotated[StrictInt, Field(gt=0)]

    @classmethod
    def from_member(cls, member: MemberView) -> Self:
        return cls(
            role=TypeAdapter(MemberRole).validate_python(member.role.value),
            resource_ids=tuple(UUID(value) for value in member.resources),
            actions=member.actions,
            expires_at=member.expires_at,
            status=member.status,
            revision=member.revision,
        )


class MemberMutationOperation(ApiModel):
    operation_id: str
    org_id: str
    status: Literal["completed"] = "completed"
    result: MemberView


@dataclass(frozen=True)
class MemberRecord:
    view: MemberView
    stored_status: MemberStatus
    activated_at: datetime | None
    activation_kind: str | None
    activation_ref: str | None
    user_status: str
    identity_provider: str
    identity_subject: str
    data_origin: DataOrigin
    organization_status: str
    organization_revision: int


@dataclass(frozen=True)
class MutationScope:
    identity: IdentityView
    member: MembershipView
    target: MemberRecord


@dataclass(frozen=True)
class MutationPlan:
    before: MemberPermissions
    after: MemberPermissions
    fields: tuple[str, ...]
    reduction: bool
