from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictInt, field_validator

from shenban.product.expression_sessions.models import FrozenModel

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


class PreviewRequest(FrozenModel):
    child_id: UUID
    resource_types: Annotated[tuple[ResourceType, ...], Field(min_length=1, max_length=5)]

    @field_validator("resource_types")
    @classmethod
    def distinct(cls, value: tuple[ResourceType, ...]) -> tuple[ResourceType, ...]:
        if len(set(value)) != len(value):
            raise ValueError("资料类型不能重复")
        return value


class ImpactEntry(FrozenModel):
    resource: InventoryResource
    count: Annotated[StrictInt, Field(ge=0)]


class ImpactSummary(FrozenModel):
    inventory: tuple[ImpactEntry, ...]
    pending_review: tuple[PendingReview, ...]


class DeletionPreview(FrozenModel):
    child_id: UUID
    resource_types: tuple[ResourceType, ...]
    impact_summary: ImpactSummary
