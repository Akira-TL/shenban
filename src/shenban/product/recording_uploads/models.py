from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, StringConstraints, model_validator

from shenban.product.children.models import ConsentPurpose
from shenban.product.errors import ApiModel
from shenban.product.grants.access import GrantPermit
from shenban.product.grants.models import PurposeConsent
from shenban.product.recordings.limits import MIN_DURATION_MS, RECOGNITION_DURATION_MS, STANDARD_DURATION_MS, pcm_size

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class PracticeRecordingRef(ApiModel):
    training_session_id: UUID
    item_id: UUID
    attempt_id: UUID


class AssessmentRecordingRef(ApiModel):
    org_id: UUID
    assessment_id: UUID
    question_id: UUID


class ReserveUpload(ApiModel):
    child_id: UUID
    purpose: ConsentPurpose
    consent_id: UUID
    mime: Literal["audio/wav"]
    byte_size: Annotated[StrictInt, Field(ge=1)]
    expected_duration_ms: Annotated[StrictInt, Field(ge=MIN_DURATION_MS, le=RECOGNITION_DURATION_MS)]
    sha256: Digest
    practice: PracticeRecordingRef | None = None
    assessment: AssessmentRecordingRef | None = None

    @model_validator(mode="after")
    def validate_recording_scope(self) -> Self:
        if self.practice is not None and self.assessment is not None:
            raise ValueError("同一录音只能绑定练习或评估")
        if (self.practice is not None or self.assessment is not None) and self.purpose != "service":
            raise ValueError("练习和评估录音仅支持必要服务用途")
        return self


class CompleteUpload(ApiModel):
    sha256: Digest


class UploadReservation(ApiModel):
    upload_id: str
    upload_url: str
    expires_at: AwareDatetime


class JobAccepted(ApiModel):
    job_id: str


class DeleteRecording(ApiModel):
    expected_revision: Annotated[StrictInt, Field(ge=1)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class DeletionAccepted(ApiModel):
    deletion_job_id: str


class RecordingDeletionInput(ApiModel):
    action: Literal["recording_deletion"] = "recording_deletion"
    recording_id: str
    purpose: ConsentPurpose
    consent_ids: tuple[str, ...]
    recording_revision: int


class RecordingDeletionJob(ApiModel):
    job_id: str
    child_id: str
    kind: Literal["deletion"] = "deletion"
    input_snapshot: RecordingDeletionInput
    status: Literal["queued", "succeeded", "failed"]
    progress: None = None
    parent_job_id: None = None
    result_ref: str | None
    error_code: str | None
    revision: int
    created_at: datetime
    updated_at: datetime
    created_by: str


class JobInput(ApiModel):
    upload_id: str
    purpose: ConsentPurpose


class RecordingJob(ApiModel):
    job_id: str
    child_id: str
    kind: Literal["recording_processing"] = "recording_processing"
    input_snapshot: JobInput
    status: JobStatus
    progress: None = None
    parent_job_id: None = None
    result_ref: str | None
    error_code: str | None
    revision: int
    created_at: datetime
    updated_at: datetime
    created_by: str
    data_origin: Literal["synthetic"] = "synthetic"


class AssessmentUploadBinding(ApiModel):
    reference: AssessmentRecordingRef
    grant: GrantPermit
    assessment_revision: int


class UploadBinding(ApiModel):
    session_id: str
    actor_id: str
    provider: str
    subject: str = Field(repr=False)
    guardian_id: str
    family_id: str
    relationship_id: str
    relationship_revision: int
    service_revision: int
    consent_bindings: tuple[PurposeConsent, ...]
    child_id: str
    data_origin: Literal["synthetic"]
    purpose: ConsentPurpose
    assessment: AssessmentUploadBinding | None = None


class UploadContext(ApiModel):
    child_id: str
    purpose: ConsentPurpose
    consent_id: str
    available: bool
    fixture_only: bool
    reason: str | None
    mime: Literal["audio/wav"] = "audio/wav"
    max_bytes: int = pcm_size(STANDARD_DURATION_MS)
    min_duration_ms: int = MIN_DURATION_MS
    max_duration_ms: int = STANDARD_DURATION_MS
    sample_rate: Literal[16000] = 16000
    channels: Literal[1] = 1
