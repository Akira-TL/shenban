from datetime import datetime
from os import environ
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, StringConstraints, model_validator

from shenban.product.pronunciation.models import MaterialRef, Policy
from shenban.product.report_authority.models import ApprovalModel
from shenban.product.report_authority.policy import load_approval_document

PositiveCount = Annotated[StrictInt, Field(gt=0)]
Phoneme = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]


class PhonemeTarget(ApprovalModel):
    target_id: UUID
    phoneme: Phoneme


class ApprovedItem(ApprovalModel):
    material: MaterialRef
    policy: Policy
    phoneme_targets: Annotated[tuple[PhonemeTarget, ...], Field(max_length=30)] = ()

    @model_validator(mode="after")
    def targets_match(self) -> Self:
        assigned = {target.target_id for target in self.phoneme_targets}
        if len(assigned) != len(self.phoneme_targets) or not assigned <= {
            item.target_id for item in self.policy.targets
        }:
            raise ValueError("音节汇总须引用批准材料中的评估目标")
        return self

    def identity(self) -> tuple[UUID, ...]:
        return (
            self.material.content_version_id,
            self.material.item_id,
            self.policy.model_version_id,
            self.policy.policy_version_id,
        )


def compatible(policy: Policy) -> tuple[object, ...]:
    return (
        policy.model_version_id,
        policy.model_label,
        policy.policy_version_id,
        policy.validation_report_id,
        policy.professional_approval_id,
        policy.scale_label,
        policy.scale_min,
        policy.scale_max,
        policy.min_age_years,
        policy.max_age_years,
        policy.error_classification_version,
    )


class ApprovedVersion(ApprovalModel):
    analysis_version: UUID
    approval_id: UUID
    purpose: Literal["guardian_pronunciation_analysis"]
    aggregation: Literal["arithmetic_mean_per_recording"]
    issued_by: UUID
    reviewed_by: UUID
    valid_from: AwareDatetime
    valid_until: AwareDatetime
    minimum_samples: PositiveCount
    minimum_phoneme_samples: PositiveCount
    minimum_error_samples: PositiveCount | None = Field(default=None, exclude_if=lambda count: count is None)
    items: Annotated[tuple[ApprovedItem, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def one_measure(self) -> Self:
        keys = {compatible(item.policy) for item in self.items}
        if (
            self.issued_by == self.reviewed_by
            or self.valid_from >= self.valid_until
            or len(keys) != 1
            or len({item.identity() for item in self.items}) != len(self.items)
            or (self.minimum_error_samples is not None and self.items[0].policy.error_classification_version is None)
        ):
            raise ValueError("分析版本须经独立审核且只包含同口径材料")
        return self


class AnalysisApprovals(ApprovalModel):
    versions: tuple[ApprovedVersion, ...]

    @model_validator(mode="after")
    def distinct(self) -> Self:
        keys = tuple(item.identity() for version in self.versions for item in version.items)
        if len(set(keys)) != len(keys) or len({item.analysis_version for item in self.versions}) != len(self.versions):
            raise ValueError("分析版本与评估材料的归属须唯一")
        return self


def active_versions(now: datetime) -> tuple[ApprovedVersion, ...]:
    configured = environ.get("SHENBAN_PRONUNCIATION_ANALYSIS_APPROVALS_PATH")
    if not configured:
        return ()
    path = Path(configured)
    if not path.is_absolute():
        return ()
    try:
        approvals = load_approval_document(path, AnalysisApprovals)
    except (OSError, ValueError):
        return ()
    return tuple(
        version
        for version in approvals.versions
        if version.valid_from <= now < version.valid_until
        and any(item.policy.verified_at <= now < item.policy.valid_until for item in version.items)
    )
