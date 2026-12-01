from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, Field, StrictBool, StrictInt, field_validator

from shenban.product.errors import ApiModel
from shenban.product.organizations.bootstrap import ADMIN_ACTIONS
from shenban.product.organizations.invitations.models import AssignmentRule, MemberPolicy
from shenban.product.organizations.members.models import MemberRole

DataAction = Literal["report.read", "plan.read", "plan.write", "progress.read", "audio.read"]
ReadAction = Literal["report.read", "plan.read", "progress.read"]


class SyntheticMemberPolicyRequest(ApiModel):
    model_config = ConfigDict(frozen=True, revalidate_instances="always")

    actor_id: UUID
    org_id: UUID
    operation_id: UUID
    expected_revision: Annotated[StrictInt, Field(ge=0)]
    enabled: StrictBool
    therapist_actions: tuple[DataAction, ...] = ()
    teacher_actions: tuple[ReadAction, ...] = ()
    collaborator_actions: tuple[ReadAction, ...] = ()

    @field_validator("enabled")
    @classmethod
    def explicit_enable(cls, value: bool) -> bool:
        if not value:
            raise ValueError("必须显式启用合成机构政策准备")
        return value

    @field_validator("therapist_actions")
    @classmethod
    def normalize_therapist(cls, value: tuple[DataAction, ...]) -> tuple[DataAction, ...]:
        return tuple(sorted(set(value)))

    @field_validator("teacher_actions", "collaborator_actions")
    @classmethod
    def normalize_readers(cls, value: tuple[ReadAction, ...]) -> tuple[ReadAction, ...]:
        return tuple(sorted(set(value)))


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
        ("support", ()),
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
            AssignmentRule(role=role, actions=actions, maximum_duration_seconds=None) for role, actions in definitions
        ),
    )
