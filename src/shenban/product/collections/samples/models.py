from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from shenban.product.children.models import ConsentPurpose
from shenban.product.collections.models import CollectionView
from shenban.product.collections.plans.models import CollectionPlanVersion
from shenban.product.collections.sample_quality.models import QualityReport
from shenban.product.contents.models import Reason
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.scenes.models import Revision

SampleStatus = Literal["quality_pending", "quality_failed", "accepted", "rejected"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]


class SubmitSample(FrozenModel):
    item_id: UUID
    attempt_id: UUID
    recording_id: UUID


class SampleAccepted(FrozenModel):
    sample_id: UUID
    quality_job_id: UUID


class SampleView(SampleAccepted):
    collection_id: UUID
    child_id: UUID
    item_id: UUID
    attempt_id: UUID
    recording_id: UUID
    purpose: ConsentPurpose
    status: SampleStatus
    confirmed: bool
    quality: QualityReport | None
    revision: Revision
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: UUID


class QualityJob(FrozenModel):
    kind: Literal["recording_quality"] = "recording_quality"
    job_id: UUID
    child_id: UUID
    status: JobStatus
    sample: SampleView
    error_code: str | None
    revision: Revision
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: UUID


class CaptureContext(FrozenModel):
    collection: CollectionView
    plan: CollectionPlanVersion
    recording_available: bool
    unavailable_reason: str | None
    samples: tuple[SampleView, ...]


class ConfirmSample(FrozenModel):
    expected_revision: Revision
    replaces_sample_id: UUID | None = None
    expected_collection_revision: Revision | None = Field(default=None, exclude_if=lambda value: value is None)


class RemoveSample(FrozenModel):
    expected_revision: Revision
    reason: Reason


class Confirmation(FrozenModel):
    sample: SampleView
    confirmed_count: int = Field(ge=0)
    collection_revision: Revision
