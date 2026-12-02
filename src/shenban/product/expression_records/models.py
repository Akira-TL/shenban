from datetime import date
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field, model_validator

from shenban.product.expression_sessions.models import FrozenModel, Text
from shenban.product.scenes.models import Revision, normalized_text

Category = Literal["daily", "training", "custom"]
Duration = Annotated[int, Field(strict=True, ge=0)]
Search = Annotated[str, BeforeValidator(normalized_text), Field(max_length=500)]


class RecordFilters(FrozenModel):
    category: Category | None = None
    q: Search = ""
    start: date | AwareDatetime | None = None
    end: date | AwareDatetime | None = None


class EffectiveFilters(FrozenModel):
    category: Category | None
    q: str
    start: float | None
    end: float | None


class RecordCursor(FrozenModel):
    actor_id: UUID
    child_id: UUID
    consent_id: UUID
    filter_digest: str
    occurred_at: AwareDatetime
    record_id: UUID


class ExpressionRecord(FrozenModel):
    record_id: UUID
    child_id: UUID
    session_id: UUID
    raw_text: str | None
    confirmed_text: Text
    category: Category
    duration_ms: Duration | None
    recording_id: UUID | None = None
    audio_url: str | None = None
    occurred_at: AwareDatetime
    revision: Revision


class RecordPatch(FrozenModel):
    expected_revision: Revision
    confirmed_text: Text | None = None
    category: Category | None = None

    @model_validator(mode="after")
    def check_change(self) -> Self:
        selected = self.model_fields_set & {"confirmed_text", "category"}
        if not selected or any(getattr(self, field) is None for field in selected):
            raise ValueError("请提供要修订的确认文字或类别。")
        return self
