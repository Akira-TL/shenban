from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Self

from pydantic import Field, field_validator, model_validator

from shenban.product.children.models import ConsentPurpose
from shenban.product.contents.models import Instant, Positive
from shenban.product.errors import ProductError
from shenban.product.report_authority.models import SYNTHETIC_PROVIDER, ApprovalModel, IdentityText, Reference, Validity
from shenban.product.report_authority.policy import load_approval_document

if TYPE_CHECKING:
    from shenban.product.recording_uploads.models import UploadBinding


class CaptureConsent(ApprovalModel):
    purpose: ConsentPurpose
    consent_id: Reference
    policy_version: IdentityText


class CaptureAssessmentScope(ApprovalModel):
    org_id: Reference
    assessment_id: Reference
    question_id: Reference


class FormalCaptureApproval(Validity):
    approval_ref: Reference
    policy_revision: Positive
    retention_until: Instant = Field(strict=False)
    processing_region: IdentityText
    processor_ref: IdentityText
    child_id: Reference
    guardian_id: Reference
    family_id: Reference
    relationship_id: Reference
    relationship_revision: Positive
    service_revision: Positive
    actor_id: Reference
    identity_provider: IdentityText
    identity_subject: IdentityText = Field(repr=False)
    purpose: ConsentPurpose
    consent_bindings: tuple[CaptureConsent, ...]
    assessment: CaptureAssessmentScope | None

    @field_validator("consent_bindings")
    @classmethod
    def ordered_consents(cls, bindings: tuple[CaptureConsent, ...]) -> tuple[CaptureConsent, ...]:
        return tuple(sorted(bindings, key=lambda item: item.purpose))

    @model_validator(mode="after")
    def consistent_scope(self) -> Self:
        purposes = {item.purpose for item in self.consent_bindings}
        if purposes != {"service", self.purpose} or len(purposes) != len(self.consent_bindings):
            raise ValueError("录音采集审批须绑定必要服务及当前用途的确切同意记录")
        if self.assessment is not None and self.purpose != "service":
            raise ValueError("评估录音审批仅适用于必要服务用途")
        if self.retention_until <= self.valid_from:
            raise ValueError("录音保留截止时间须晚于采集批准的开始时间")
        return self

    def matches(self, scope: UploadBinding) -> bool:
        return (
            (str(self.child_id), str(self.guardian_id), str(self.family_id), str(self.relationship_id))
            == (scope.child_id, scope.guardian_id, scope.family_id, scope.relationship_id)
            and (self.relationship_revision, self.service_revision)
            == (scope.relationship_revision, scope.service_revision)
            and (str(self.actor_id), self.identity_provider, self.identity_subject)
            == (scope.actor_id, scope.provider, scope.subject)
            and self.purpose == scope.purpose
            and tuple((item.purpose, str(item.consent_id), item.policy_version) for item in self.consent_bindings)
            == tuple(sorted((item.purpose, item.consent_id, item.policy_version) for item in scope.consent_bindings))
            and matches_assessment(self.assessment, scope)
        )


class FormalCaptureApprovals(ApprovalModel):
    approvals: tuple[FormalCaptureApproval, ...]


def matches_assessment(expected: CaptureAssessmentScope | None, scope: UploadBinding) -> bool:
    capture = scope.assessment
    if expected is None or capture is None:
        return expected is None and capture is None
    reference, grant = capture.reference, capture.grant
    return (
        (expected.org_id, expected.assessment_id, expected.question_id)
        == (reference.org_id, reference.assessment_id, reference.question_id)
        and (grant.org_id, grant.resource_id, grant.child_id)
        == (str(expected.org_id), str(expected.assessment_id), scope.child_id)
        and (grant.actor_id, grant.identity_provider, grant.identity_subject)
        == (scope.actor_id, scope.provider, scope.subject)
        and (grant.relationship_id, grant.relationship_revision, grant.consent_bindings)
        == (scope.relationship_id, scope.relationship_revision, scope.consent_bindings)
        and grant.data_origin == "real"
        and grant.scope == "assessment.write"
        and grant.purpose == "service"
    )


def unavailable(message: str) -> ProductError:
    return ProductError(503, "RETENTION_POLICY_UNAVAILABLE", message)


def formal_capture_approval(scope: UploadBinding, now: datetime) -> FormalCaptureApproval:
    if scope.data_origin != "real" or scope.provider == SYNTHETIC_PROVIDER:
        raise ProductError(403, "GRANT_DENIED", "正式录音采集审批要求真实资料及正式账号绑定")
    path = Path(os.environ.get("SHENBAN_RECORDING_CAPTURE_APPROVALS_PATH", ""))
    if not path.is_absolute():
        raise unavailable("正式录音采集审批须配置私有文件的绝对路径")
    region = os.environ.get("SHENBAN_RECORDING_PROCESSING_REGION", "")
    processor = os.environ.get("SHENBAN_RECORDING_PROCESSOR_REF", "")
    if not region.strip() or not processor.strip():
        raise unavailable("正式录音采集须配置处理地区和服务商引用")
    if now.utcoffset() is None:
        raise unavailable("正式录音采集审批须使用带时区的核对时间")
    try:
        document = load_approval_document(path, FormalCaptureApprovals)
    except (OSError, ValueError):
        raise unavailable("正式录音采集审批文件不可用") from None
    matches = tuple(
        approval
        for approval in document.approvals
        if approval.valid_at(now)
        and now < approval.retention_until
        and (approval.processing_region, approval.processor_ref) == (region, processor)
        and approval.matches(scope)
    )
    if len(matches) != 1:
        raise unavailable("当前录音范围和部署条件没有唯一有效的正式采集审批")
    return matches[0]
