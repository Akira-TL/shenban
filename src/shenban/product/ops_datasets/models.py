from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StrictInt, StringConstraints, model_validator

from shenban.product.contents.models import Instant
from shenban.product.errors import ApiModel

Split = Literal["train", "validation", "test"]
DatasetStatus = Literal["draft", "in_review", "approved", "frozen", "blocked"]
Availability = Literal["available", "blocked", "unknown"]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Revision = Annotated[StrictInt, Field(ge=1, le=2**53 - 1)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
SampleIds = Annotated[tuple[UUID, ...], Field(min_length=1)]


class SampleSelection(ApiModel):
    project_id: UUID
    sample_ids: SampleIds

    @model_validator(mode="after")
    def unique_samples(self) -> Self:
        if len(set(self.sample_ids)) != len(self.sample_ids):
            raise ValueError("清单中存在重复样本")
        return self


class DatasetCreate(SampleSelection):
    name: Name
    split: Split
    consent_snapshot_id: UUID
    derived_from_version_id: UUID | None = None


class ExpectedRevision(ApiModel):
    expected_revision: Revision


class DatasetReview(ExpectedRevision):
    decision: Literal["submit", "approve", "return"]
    reason: Reason | None = None

    @model_validator(mode="after")
    def require_reason(self) -> Self:
        if self.decision == "return" and self.reason is None:
            raise ValueError("退回时须填写原因")
        return self


class DatasetFreeze(ExpectedRevision):
    isolation_report_id: UUID | None = None


class DatasetBlock(ExpectedRevision):
    reason: Reason


class SampleCandidate(ApiModel):
    sample_id: UUID
    annotation_revision: Revision
    approved_at: Instant
    valid_until: Instant


class SampleEvidence(ApiModel):
    sample_id: UUID
    child_id: UUID
    speaker_key: Digest
    speaker_approval_ref: UUID
    recording_id: UUID
    recording_revision: Revision
    recording_sha256: Digest
    annotation_id: UUID
    annotation_revision: Revision
    approved_at: Instant
    quality_algorithm_version: str
    consent_ids: tuple[UUID, ...]
    model_consent_id: UUID
    model_policy_version: str
    grant_id: UUID
    grant_version: Revision
    valid_until: Instant


class ConsentSnapshot(ApiModel):
    consent_snapshot_id: UUID
    project_id: UUID
    manifest_hash: Digest
    sample_count: int
    created_at: Instant
    valid_until: Instant


class IsolationReport(ApiModel):
    isolation_report_id: UUID
    dataset_version_id: UUID
    manifest_hash: Digest
    split: Split
    passed: bool
    checked_at: Instant
    approved_revision: Revision | None = None


class Dataset(ApiModel):
    dataset_id: UUID
    dataset_version_id: UUID
    project_id: UUID
    name: Name
    split: Split
    revision: Revision
    status: DatasetStatus
    availability: Availability
    availability_reason: str | None
    sample_count: int
    sample_ids: tuple[UUID, ...] | None = None
    manifest_hash: Digest
    consent_snapshot_id: UUID
    isolation_report: IsolationReport | None
    derived_from_version_id: UUID | None
    approved_at: Instant | None
    frozen_at: Instant | None
    valid_until: Instant
    created_at: Instant
    updated_at: Instant


class FrozenDataset(ApiModel):
    dataset_id: UUID
    dataset_version_id: UUID
    split: Split
    manifest_hash: Digest
    consent_snapshot_id: UUID
    isolation_report_id: UUID
    sample_count: int
    valid_until: Instant
