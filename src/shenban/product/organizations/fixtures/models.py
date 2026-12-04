from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, Field, StrictBool, StrictInt, field_validator, model_validator

from shenban.product.errors import ApiModel
from shenban.product.grants.models import GrantScope
from shenban.product.organizations.bootstrap import ADMIN_ACTIONS
from shenban.product.organizations.invitations.models import AssignmentRule, MemberPolicy
from shenban.product.organizations.members.models import MemberRole

DataAction = GrantScope
ReadAction = Literal["report.read", "plan.read", "progress.read"]
TaskAction = Literal["collaboration.read", "collaboration.write"]
TherapistAction = Literal[DataAction, TaskAction]
TeamAction = Literal[ReadAction, TaskAction]
OPS_DEMO_ORGANIZATION = "声伴合成运营演示机构"
OPS_DEMO_ACTIONS = ("ops.models.read", "ops.monitoring.read")
OPS_DEMO_MEMBERSHIP_SECONDS = 172_800


class SyntheticMemberPolicyRequest(ApiModel):
    model_config = ConfigDict(frozen=True, revalidate_instances="always")

    actor_id: UUID
    org_id: UUID
    operation_id: UUID
    expected_revision: Annotated[StrictInt, Field(ge=0)]
    enabled: StrictBool
    therapist_actions: tuple[TherapistAction, ...] = ()
    teacher_actions: tuple[TeamAction, ...] = ()
    collaborator_actions: tuple[TeamAction, ...] = ()
    readonly_operations: StrictBool = Field(default=False, exclude_if=lambda enabled: not enabled)

    @field_validator("enabled")
    @classmethod
    def explicit_enable(cls, value: bool) -> bool:
        if not value:
            raise ValueError("必须显式启用合成机构政策准备")
        return value

    @field_validator("therapist_actions")
    @classmethod
    def normalize_therapist(cls, value: tuple[TherapistAction, ...]) -> tuple[TherapistAction, ...]:
        return tuple(sorted(set(value)))

    @field_validator("teacher_actions", "collaborator_actions")
    @classmethod
    def normalize_team(cls, value: tuple[TeamAction, ...]) -> tuple[TeamAction, ...]:
        return tuple(sorted(set(value)))

    @model_validator(mode="after")
    def operations_only(self) -> Self:
        if self.readonly_operations and (self.therapist_actions or self.teacher_actions or self.collaborator_actions):
            raise ValueError("合成运营演示政策只允许配置运营只读动作")
        return self


class SyntheticPolicyInstallation(ApiModel):
    actor_id: UUID
    org_id: UUID
    operation_id: UUID
    revision: Annotated[StrictInt, Field(ge=1)]
    policy_version: str
    installed_at: AwareDatetime
    data_origin: Literal["synthetic"] = "synthetic"
    provisional: Literal[True] = True


class SyntheticPolicySnapshot(ApiModel):
    installation: SyntheticPolicyInstallation
    request: SyntheticMemberPolicyRequest
    policy: MemberPolicy


def fixture_policy(request: SyntheticMemberPolicyRequest) -> MemberPolicy:
    definitions: tuple[tuple[MemberRole, tuple[str, ...]], ...] = (
        ("admin", ADMIN_ACTIONS),
        ("therapist", request.therapist_actions),
        ("teacher", request.teacher_actions),
        ("collaborator", request.collaborator_actions),
        ("algorithm", ()),
        ("annotator", ()),
        ("support", OPS_DEMO_ACTIONS if request.readonly_operations else ()),
        ("reviewer", ()),
        ("release_executor", ()),
    )
    return MemberPolicy(
        available=True,
        org_id=request.org_id,
        data_origin="synthetic",
        policy_version=f"synthetic-member-fixture-{request.operation_id}",
        provisional=True,
        invitation_lifetime_seconds=1800,
        rules=tuple(
            AssignmentRule(
                role=role,
                actions=actions,
                maximum_duration_seconds=OPS_DEMO_MEMBERSHIP_SECONDS
                if role == "support" and request.readonly_operations
                else None,
            )
            for role, actions in definitions
        ),
    )
