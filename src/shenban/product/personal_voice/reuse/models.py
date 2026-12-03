from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from shenban.product.collections.sample_quality.models import QualityReport
from shenban.product.contents.models import Reason
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.grants.access import GrantPermit
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.scenes.models import Revision


class ReusePlan(FrozenModel):
    version_id: UUID
    title: str


class ReuseCandidate(FrozenModel):
    source_sample_id: UUID
    source_revision: Revision
    recording_id: UUID
    item_id: UUID
    text: str
    duration_ms: int


class ReuseDirectory(FrozenModel):
    child_id: UUID
    consent_id: UUID
    plans: tuple[ReusePlan, ...]
    plan_version_id: UUID | None
    candidates: tuple[ReuseCandidate, ...]


class ConfirmReuse(FrozenModel):
    source_sample_id: UUID
    source_revision: Revision
    item_id: UUID
    expected_revision: Revision
    reuse_confirmed: Literal[True]


class RemoveReuse(FrozenModel):
    expected_revision: Revision
    reason: Reason


class ReusedSample(FrozenModel):
    reuse_id: UUID
    source_sample_id: UUID
    source_revision: Revision
    collection_id: UUID
    child_id: UUID
    recording_id: UUID
    recording_revision: Revision
    item_id: UUID
    quality: QualityReport
    consent_id: UUID
    recognition_consent_id: UUID
    original_collection_id: UUID
    policy_ref: UUID
    policy_version: str
    confirmed_by: UUID
    confirmed_at: AwareDatetime


class StoredReuse(ReusedSample):
    approval_binding: str | None = Field(default=None, exclude_if=lambda value: value is None)


class ReusedSamples(FrozenModel):
    collection_id: UUID
    child_id: UUID
    revision: Revision
    samples: tuple[ReusedSample, ...]


class ReuseOutcome(FrozenModel):
    sample: ReusedSample
    confirmed: bool
    collection_revision: Revision


class ReuseReadAuthority(FrozenModel):
    reuse_id: UUID
    recognition: UploadBinding
    permit: GrantPermit
    approval_binding: str | None = Field(default=None, exclude_if=lambda value: value is None)
