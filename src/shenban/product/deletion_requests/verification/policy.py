from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

from pydantic import Field, field_validator

from shenban.product.contents.models import Positive
from shenban.product.deletion_requests.models import ResourceType
from shenban.product.errors import ProductError
from shenban.product.identity.models import Role
from shenban.product.report_authority.models import SYNTHETIC_PROVIDER, ApprovalModel, IdentityText, Reference, Validity
from shenban.product.report_authority.policy import load_approval_document

if TYPE_CHECKING:
    from shenban.product.grants.ownership import GrantOwner


class FormalDeletionApproval(Validity):
    approval_ref: Reference
    policy_revision: Positive
    child_id: Reference
    guardian_id: Reference
    identity_provider: IdentityText
    identity_subject: IdentityText = Field(repr=False)
    relationship_id: Reference
    relationship_revision: Positive
    processing_region: IdentityText
    processor_ref: IdentityText
    resource_types: Annotated[tuple[ResourceType, ...], Field(min_length=1)]

    @field_validator("resource_types")
    @classmethod
    def distinct_resources(cls, value: tuple[ResourceType, ...]) -> tuple[ResourceType, ...]:
        if len(set(value)) != len(value):
            raise ValueError("正式资料处置批准的资料类型不能重复")
        return value

    def matches(self, owner: GrantOwner) -> bool:
        identity = owner.identity
        return (
            str(self.child_id) == owner.child_id
            and (str(self.guardian_id), self.identity_provider, self.identity_subject)
            == (identity.user_id, identity.identity_provider, identity.identity_subject)
            and (str(self.relationship_id), self.relationship_revision)
            == (owner.relationship_id, owner.relationship_revision)
        )


class FormalDeletionApprovals(ApprovalModel):
    approvals: tuple[FormalDeletionApproval, ...]


def _unavailable(message: str) -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", message)


def formal_deletion_approval(owner: GrantOwner, now: datetime) -> FormalDeletionApproval:
    if now.utcoffset() is None:
        raise _unavailable("正式资料处置审批须使用带时区的核对时间")
    identity = owner.identity
    verified_at = identity.verified_at
    if (
        owner.data_origin != "real"
        or identity.status != "active"
        or Role.GUARDIAN not in identity.roles
        or Role.CHILD in identity.roles
        or identity.identity_provider in (SYNTHETIC_PROVIDER, "child_workspace")
        or verified_at is None
        or verified_at.utcoffset() is None
        or verified_at > now
    ):
        raise ProductError(403, "GRANT_DENIED", "正式资料处置审批要求真实儿童及已验证的当前监护账号")
    path = Path(os.environ.get("SHENBAN_DELETION_APPROVALS_PATH", ""))
    if not path.is_absolute():
        raise _unavailable("正式资料处置审批须配置私有文件的绝对路径")
    region = os.environ.get("SHENBAN_DELETION_PROCESSING_REGION", "")
    processor = os.environ.get("SHENBAN_DELETION_PROCESSOR_REF", "")
    if not region.strip() or not processor.strip():
        raise _unavailable("正式资料处置须配置处理地区和处置方引用")
    try:
        document = load_approval_document(path, FormalDeletionApprovals)
    except (OSError, ValueError):
        raise _unavailable("正式资料处置审批文件不可用") from None
    matches = tuple(
        approval
        for approval in document.approvals
        if approval.valid_at(now)
        and (approval.processing_region, approval.processor_ref) == (region, processor)
        and approval.matches(owner)
    )
    if len(matches) != 1:
        raise _unavailable("当前儿童、监护关系及部署条件没有唯一有效的正式处置审批")
    return matches[0]
