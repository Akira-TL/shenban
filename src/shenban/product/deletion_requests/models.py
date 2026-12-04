from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field, StrictInt, field_validator, model_validator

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
    "voice_model_jobs",
    "voice_profile_versions",
    "adaptation_jobs",
    "recognition_model_references",
]
PendingReview = Literal[
    "retention_policy", "backup_recovery", "recognition_model_disposition", "voice_model_disposition"
]
Count = Annotated[StrictInt, Field(ge=0)]
DeletionReason = Annotated[str, BeforeValidator(normalized_text), Field(min_length=1, max_length=200)]


class VoiceErasureAuthority(FrozenModel):
    approval_ref: str
    provider: str
    gateway_url: str
    disposal_policy_ref: str
    data_origin: Literal["real", "synthetic"]


class VoiceErasureTarget(FrozenModel):
    voice_job_id: UUID
    consent_id: UUID
    voice_id: UUID | None = None
    voice_version_id: UUID | None = None
    model_ref: str | None = Field(default=None, repr=False)
    contacted: bool
    authority: VoiceErasureAuthority

    @model_validator(mode="after")
    def version_shape(self) -> Self:
        if (self.voice_id is None) != (self.voice_version_id is None):
            raise ValueError("声线标识与版本标识须同时存在")
        if self.model_ref is not None and not self.contacted:
            raise ValueError("有外部模型的声线需要执行服务确认")
        return self


class VoiceReuseOperationKey(FrozenModel):
    actor_id: UUID
    operation_id: UUID


class VoiceReuseErasure(FrozenModel):
    removed: Count
    operations: tuple[VoiceReuseOperationKey, ...]


class VoiceErasurePlan(FrozenModel):
    targets: tuple[VoiceErasureTarget, ...] = ()
    sample_ids: tuple[UUID, ...] = ()
    reuse_ids: tuple[UUID, ...] = Field(default=(), exclude_if=lambda value: not value)
    reuse_erasure: VoiceReuseErasure | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def matched_reuse_count(self) -> Self:
        if self.reuse_erasure is not None and self.reuse_erasure.removed != len(self.reuse_ids):
            raise ValueError("声线复用处置数量与冻结范围不一致")
        return self


class PreviewRequest(FrozenModel):
    child_id: UUID
    resource_types: Annotated[tuple[ResourceType, ...], Field(min_length=1, max_length=5)]
    voice_version_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    voice_plan: VoiceErasurePlan | None = Field(
        default=None, exclude_if=lambda value: value is None, repr=False, json_schema_extra={"readOnly": True}
    )

    @property
    def includes_voices(self) -> bool:
        return self.includes_recordings or "voice_profiles" in self.resource_types

    @property
    def includes_voice_samples(self) -> bool:
        return "voice_profiles" in self.resource_types and self.voice_version_id is None

    @property
    def includes_models(self) -> bool:
        return self.includes_recordings or "recognition_profiles" in self.resource_types

    @property
    def includes_recordings(self) -> bool:
        return self.whole_child or "recordings" in self.resource_types

    @property
    def whole_child(self) -> bool:
        return "child_profile" in self.resource_types

    @model_validator(mode="after")
    def voice_range(self) -> Self:
        if self.voice_version_id is not None and self.resource_types != ("voice_profiles",):
            raise ValueError("指定声线版本须单独提交个人声线处置")
        if self.voice_plan is not None and not self.includes_voices:
            raise ValueError("该范围无法登记声线处置清单")
        return self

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
    voice_version_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)


class VerifyDeletion(PreviewRequest):
    credential: Credential = Field(repr=False)


class VerifiedDeletion(FrozenModel):
    guardian_proof_ref: str = Field(repr=False)
    valid_until: AwareDatetime


class DeletionAvailability(FrozenModel):
    child_id: UUID
    resource_types: tuple[ResourceType, ...]
    verification_mode: Literal["local_credential", "trusted_guardian", "unavailable"]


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
    voice_jobs: Count = Field(default=0, exclude_if=lambda value: value == 0)
    voice_profile_versions: Count = Field(default=0, exclude_if=lambda value: value == 0)


class ChildDisposition(FrozenModel):
    avatar_assets: Count
    avatar_assets_disposed: Count
    profile_disposed: bool


class MediaDisposition(FrozenModel):
    recordings: Count
    recordings_disposed: Count
    uploads: Count
    uploads_disposed: Count


class DeviceMediaDisposition(FrozenModel):
    pending_recordings: Count
    pending_playbacks: Count
    pending_bindings: Count = Field(default=0, exclude_if=lambda value: value == 0)
    pending_pairings: Count = Field(default=0, exclude_if=lambda value: value == 0)


class DeviceBindingErasureTarget(FrozenModel):
    binding_id: UUID
    operation_id: UUID
    device_id: UUID
    child_id: UUID
    guardian_id: UUID
    protocol_version: str
    binding_revision: Annotated[StrictInt, Field(ge=1)]


class DevicePairingErasureTarget(FrozenModel):
    pairing_id: UUID
    scan_id: UUID
    binding_id: UUID
    operation_id: UUID
    child_id: UUID
    guardian_id: UUID
    device_id: UUID
    protocol_version: str
    model_id: str
    identifier_suffix: str
    physically_confirmed_at: AwareDatetime
    expires_at: AwareDatetime
    original_binding: DeviceBindingErasureTarget | None = None

    @model_validator(mode="after")
    def matches_original_binding(self) -> Self:
        original = self.original_binding
        if self.physically_confirmed_at >= self.expires_at:
            raise ValueError("配对确认须发生在原配对有效期内")
        if original is not None and (
            original.binding_id,
            original.operation_id,
            original.device_id,
            original.child_id,
            original.guardian_id,
            original.protocol_version,
        ) != (
            self.binding_id,
            self.operation_id,
            self.device_id,
            self.child_id,
            self.guardian_id,
            self.protocol_version,
        ):
            raise ValueError("配对处置与原绑定范围不一致")
        return self


class ModelDisposition(FrozenModel):
    jobs: Count
    jobs_disposed: Count
    profiles: Count


class VoiceDisposition(FrozenModel):
    jobs: Count
    local_dispositions: Count
    confirmed_cancellations: Count
    confirmed_model_revocations: Count
    pending_gateway: Count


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
    device_media_disposition: DeviceMediaDisposition | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    voice_disposition: VoiceDisposition | None = Field(default=None, exclude_if=lambda value: value is None)
    voice_version_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    error_code: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class DeletionReceipt(FrozenModel):
    job: DeletionJob
    impact_summary: ImpactSummary
