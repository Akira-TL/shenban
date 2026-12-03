from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field, StrictInt, field_validator

from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.identity.models import Credential
from shenban.product.scenes.models import normalized_text

ResourceType = Literal["child_profile", "recordings", "expression_records", "recognition_profiles", "voice_profiles"]
InventoryResource = Literal[
    "child_profile",
    "guardian_relationships",
    "avatar_assets",
    "purpose_consents",
    "object_grants",
    "custom_scenes",
    "reading_progress",
    "reading_drafts",
    "family_observations",
    "assessment_tasks",
    "assessment_report_versions",
    "report_exports",
    "training_plan_versions",
    "recording_entries",
    "recording_uploads",
    "expression_sessions",
    "expression_recognition_jobs",
    "expression_records",
    "expression_record_versions",
    "playback_attempts",
    "expression_export_files",
    "active_expression_exports",
    "recognition_samples",
    "voice_samples",
    "adaptation_jobs",
    "recognition_model_references",
]
PendingReview = Literal[
    "retention_policy", "backup_recovery", "recognition_model_disposition", "voice_model_disposition"
]
Count = Annotated[StrictInt, Field(ge=0)]
DeletionReason = Annotated[str, BeforeValidator(normalized_text), Field(min_length=1, max_length=200)]


class PreviewRequest(FrozenModel):
    child_id: UUID
    resource_types: Annotated[tuple[ResourceType, ...], Field(min_length=1, max_length=5)]

    @property
    def includes_models(self) -> bool:
        return self.includes_recordings or "recognition_profiles" in self.resource_types

    @property
    def includes_recordings(self) -> bool:
        return self.whole_child or "recordings" in self.resource_types

    @property
    def whole_child(self) -> bool:
        return "child_profile" in self.resource_types

    @field_validator("resource_types")
    @classmethod
    def distinct(cls, value: tuple[ResourceType, ...]) -> tuple[ResourceType, ...]:
        if len(set(value)) != len(value):
            raise ValueError("资料类型不能重复")
        return value


class ImpactEntry(FrozenModel):
    resource: InventoryResource
    count: Count


class ImpactSummary(FrozenModel):
    inventory: tuple[ImpactEntry, ...]
    pending_review: tuple[PendingReview, ...]


class DeletionPreview(FrozenModel):
    child_id: UUID
    resource_types: tuple[ResourceType, ...]
    impact_summary: ImpactSummary


class VerifyDeletion(PreviewRequest):
    credential: Credential = Field(repr=False)


class VerifiedDeletion(FrozenModel):
    guardian_proof_ref: str = Field(repr=False)
    valid_until: AwareDatetime


class DeletionAvailability(FrozenModel):
    child_id: UUID
    resource_types: tuple[ResourceType, ...]
    verification_mode: Literal["local_credential", "unavailable"]


class DeletionSubject(FrozenModel):
    child_id: UUID
    nickname: str
    state: Literal["active", "archived", "erasing", "erased"]


class SubmitDeletion(PreviewRequest):
    reason: DeletionReason = Field(repr=False)
    guardian_proof_ref: Credential = Field(repr=False)


class DeletionResult(FrozenModel):
    expression_records: Count
    expression_sessions: Count
    expression_exports: Count
    recordings: Count = 0
    recording_uploads: Count = 0
    collection_samples: Count = 0
    adaptation_jobs: Count = 0
    profile_versions: Count = 0
    child_profiles: Count = 0


class ChildDisposition(FrozenModel):
    avatar_assets: Count
    avatar_assets_disposed: Count
    profile_disposed: bool


class MediaDisposition(FrozenModel):
    recordings: Count
    recordings_disposed: Count
    uploads: Count
    uploads_disposed: Count


class ModelDisposition(FrozenModel):
    jobs: Count
    jobs_disposed: Count
    profiles: Count


class DeletionJob(FrozenModel):
    job_id: UUID
    child_id: UUID
    resource_types: tuple[ResourceType, ...]
    kind: Literal["deletion"] = "deletion"
    status: Literal["queued", "succeeded", "failed"]
    progress: None = None
    revision: Annotated[StrictInt, Field(ge=1)]
    result: DeletionResult | None = None
    media_disposition: MediaDisposition | None = None
    model_disposition: ModelDisposition | None = None
    child_disposition: ChildDisposition | None = None
    error_code: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class DeletionReceipt(FrozenModel):
    job: DeletionJob
    impact_summary: ImpactSummary
