from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field, field_serializer

from shenban.product.expression_records.models import Category, Duration, RecordFilters
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.grants.models import DataOrigin
from shenban.product.scenes.models import Revision, normalized_text

Purpose = Annotated[str, BeforeValidator(normalized_text), Field(min_length=1, max_length=200)]
ExportStatus = Literal["queued", "running", "completed", "failed", "expired"]


class CreateExport(FrozenModel):
    resource_type: Literal["expression_records"]
    child_id: UUID
    filters: RecordFilters
    format: Literal["json"]
    purpose: Purpose


class ExportScope(FrozenModel):
    resource_type: Literal["expression_records"]
    child_id: UUID
    filter_snapshot: RecordFilters

    @field_serializer("filter_snapshot", when_used="json")
    def serialize_filters(self, filters: RecordFilters) -> dict[str, str]:
        return filters.model_dump(mode="json", by_alias=True, exclude_defaults=True)


class ExportRequest(ExportScope):
    export_id: UUID
    requester_id: UUID
    format: Literal["json"]
    purpose: Purpose
    status: ExportStatus
    expires_at: AwareDatetime
    file_ref: UUID | None = None
    error_code: str | None = None
    revision: Revision


class ExportBinding(FrozenModel):
    identity_provider: str
    identity_subject: str
    family_id: str
    relationship_id: str
    relationship_revision: int
    consent_id: str
    consent_revision: int
    data_origin: DataOrigin


class FileScope(ExportScope):
    timezone: str


class ExportedRecord(FrozenModel):
    record_id: UUID
    child_id: UUID
    occurred_at: AwareDatetime
    raw_text: str | None
    confirmed_text: str
    category: Category
    duration_ms: Duration | None
    revision: Revision


class ExportFile(FrozenModel):
    version: Literal[1] = 1
    scope: FileScope
    generated_at: AwareDatetime
    records: tuple[ExportedRecord, ...]
