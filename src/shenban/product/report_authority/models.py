from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, ConfigDict, Field, field_validator, model_validator

from shenban.product.contents.models import Instant, Positive
from shenban.product.errors import ApiModel

ReportAction = Literal["review", "sign"]
SYNTHETIC_PROVIDER = "local_research"


def _nonzero_uuid(value: UUID) -> UUID:
    if value.int == 0:
        raise ValueError("标识不能是全零 UUID")
    return value


def _identity_text(value: str) -> str:
    if value != value.strip() or not value.isprintable():
        raise ValueError("身份标识须使用原始非空文本，且无首尾空白或控制字符")
    return value


Reference = Annotated[UUID, AfterValidator(_nonzero_uuid)]
IdentityText = Annotated[str, Field(min_length=1), AfterValidator(_identity_text)]


class ApprovalModel(ApiModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)


class Validity(ApprovalModel):
    valid_from: Instant = Field(strict=False, description="含起始时刻，须带时区")
    expires_at: Instant = Field(strict=False, description="不含截止时刻，须带时区")

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.valid_from >= self.expires_at:
            raise ValueError("有效期截止时间须晚于起始时间")
        return self

    def valid_at(self, now: datetime) -> bool:
        return self.valid_from <= now < self.expires_at


class QualificationEntry(Validity):
    qualification_ref: Reference = Field(description="原始资格凭据的标识")
    user_id: Reference = Field(description="声伴服务端账号标识")
    identity_provider: IdentityText
    identity_subject: IdentityText
    actions: Annotated[tuple[ReportAction, ...], Field(min_length=1, max_length=2)]

    @field_validator("identity_provider")
    @classmethod
    def external_provider(cls, value: str) -> str:
        if value in (SYNTHETIC_PROVIDER, "child_workspace"):
            raise ValueError("本机研究身份与儿童会话身份不能列入报告资格材料")
        return value

    @field_validator("actions")
    @classmethod
    def unique_actions(cls, value: tuple[ReportAction, ...]) -> tuple[ReportAction, ...]:
        if len(set(value)) != len(value):
            raise ValueError("同一资格不能重复列出同一动作")
        return value


class OrganizationApproval(Validity):
    org_id: Reference = Field(description="声伴服务端机构标识")
    policy_ref: Reference = Field(description="原始审批材料的标识")
    policy_revision: Positive
    purpose: Literal["rehabilitation_support_record"] = Field(description="康复辅助记录")
    qualifications: tuple[QualificationEntry, ...]

    @field_validator("qualifications")
    @classmethod
    def unique_references(cls, value: tuple[QualificationEntry, ...]) -> tuple[QualificationEntry, ...]:
        if len({entry.qualification_ref for entry in value}) != len(value):
            raise ValueError("同一份机构审批中资格标识不能重复")
        return value


class ReportApprovals(ApprovalModel):
    approvals: tuple[OrganizationApproval, ...] = Field(description="各机构当前的报告资格审批材料")

    @field_validator("approvals")
    @classmethod
    def unique_organizations(cls, value: tuple[OrganizationApproval, ...]) -> tuple[OrganizationApproval, ...]:
        if len({approval.org_id for approval in value}) != len(value):
            raise ValueError("同一机构只能配置一份当前审批")
        return value
