from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, SecretStr, StrictBool, StrictInt, StringConstraints, model_validator

from shenban.product.contents.models import Reason
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.expression_sessions.playback.models import PresetVoice
from shenban.product.grants.models import DataOrigin
from shenban.product.personal_voice.reuse.models import ReuseReadAuthority
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.scenes.models import Revision

Reference = Annotated[str, StringConstraints(min_length=1, max_length=256, pattern=r"^[^\s\x00-\x1f\x7f]+$")]
Counter = Annotated[StrictInt, Field(ge=0)]
Positive = Annotated[StrictInt, Field(ge=1)]
Progress = Annotated[StrictInt, Field(ge=0, le=100)]
JobStatus = Literal["queued", "running", "validating", "cancel_requested", "cancelled", "failed", "succeeded"]
TERMINAL = frozenset(("cancelled", "failed", "succeeded"))
PREVIEW_TEXT = "你好，我是声伴。"


class VoiceApproval(FrozenModel):
    approval_ref: Reference
    provider: Reference
    gateway_url: str
    data_origin: DataOrigin
    plan_version_id: UUID
    sample_rate: Positive
    minimum_samples: Positive
    minimum_duration_ms: Positive
    safety_policy_ref: Reference
    synthesis_policy_ref: Reference
    disposal_policy_ref: Reference
    speaker_verification_policy_ref: Reference
    approved_at: AwareDatetime
    expires_at: AwareDatetime
    recognition_reuse_allowed: StrictBool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def valid_dates(self) -> Self:
        if self.expires_at <= self.approved_at:
            raise ValueError("声线服务批准期限无效")
        return self


class SourceSample(FrozenModel):
    sample_id: UUID
    item_id: UUID
    recording_id: UUID
    recording_revision: Revision
    duration_ms: Positive
    algorithm_version: str


class JobInput(FrozenModel):
    approval: VoiceApproval
    authority: UploadBinding
    consent_id: UUID
    collection_revision: Revision
    samples: tuple[SourceSample, ...]
    reuses: tuple[ReuseReadAuthority, ...] = ()


class BuildRequest(FrozenModel):
    purpose: Literal["voice_synthesis"]
    consent_id: UUID
    expected_revision: Revision


class JobCommand(FrozenModel):
    expected_revision: Revision
    reason: Reason | None = None


class JobSummary(FrozenModel):
    plan_version_id: UUID
    approval_ref: Reference
    sample_count: Counter


class VoiceReadyReceipt(FrozenModel):
    event_id: UUID
    voice_id: UUID
    version_id: UUID
    version: Revision


class VoiceJob(FrozenModel):
    kind: Literal["voice_build"] = "voice_build"
    job_id: UUID
    child_id: UUID
    collection_id: UUID
    consent_id: UUID
    input_snapshot: JobSummary
    status: JobStatus
    progress: Progress | None = None
    revision: Revision
    parent_job_id: UUID | None = None
    result_ref: UUID | None = None
    ready_event: VoiceReadyReceipt | None = Field(default=None, exclude_if=lambda value: value is None)
    error_code: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: UUID


class BuildPreview(FrozenModel):
    collection_id: UUID
    child_id: UUID
    consent_id: UUID
    collection_revision: Revision
    available: bool = False
    reason: str | None = None
    sample_count: Counter | None = None
    minimum_samples: Positive | None = None
    sample_rate: Positive | None = None
    latest_job: VoiceJob | None = None


class SafetyReceipt(FrozenModel):
    child_id: UUID
    consent_id: UUID
    source_sample_ids: tuple[UUID, ...]
    model_ref: Reference
    safety_report_id: UUID
    safety_policy_ref: Reference
    synthesis_policy_ref: Reference
    speaker_verification_policy_ref: Reference
    traceability_ref: Reference
    assessed_at: AwareDatetime
    expires_at: AwareDatetime
    speaker_verified: Literal[True]
    passed: Literal[True]


class PersonalVoice(FrozenModel):
    voice_id: UUID
    child_id: UUID
    version_id: UUID
    version: Revision
    kind: Literal["personal"] = "personal"
    consent_id: UUID
    source_sample_ids: tuple[UUID, ...]
    safety_report_id: UUID | None
    label: str = "我的专属声音"
    status: Literal["ready", "unavailable", "revoked"] = "ready"
    enabled: bool = False
    disabled_reason: str | None = None
    revision: Revision = 1


class VoiceReadyEvent(FrozenModel):
    voice_id: UUID
    version_id: UUID
    job_id: UUID


class VoiceSelection(FrozenModel):
    voice_id: UUID
    voice_version: UUID
    revision: Counter


class VoiceDirectory(FrozenModel):
    child_id: UUID
    consent_id: UUID | None
    can_manage: bool
    collection_available: bool
    collection_plan_version_id: UUID | None
    collection_unavailable_reason: str | None
    voices: tuple[PresetVoice | PersonalVoice, ...]
    selected_voice_id: UUID | None
    selected_voice_version: UUID | None
    selection_available: bool
    revision: Counter


class VoiceReference(FrozenModel):
    voice_id: UUID
    voice_version: UUID


class SelectVoice(VoiceReference):
    expected_revision: Counter


class ToggleVoice(FrozenModel):
    enabled: StrictBool
    guardian_proof_ref: UUID
    expected_revision: Revision


class VerifyGuardian(FrozenModel):
    enabled: StrictBool
    expected_revision: Revision
    credential: Annotated[SecretStr, Field(min_length=1, max_length=4096)]


class GuardianProof(FrozenModel):
    guardian_proof_ref: UUID
    expires_at: AwareDatetime
