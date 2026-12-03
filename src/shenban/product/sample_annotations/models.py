from datetime import datetime
from typing import Annotated, Literal, Self
from unicodedata import normalize
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, field_validator, model_validator

from shenban.product.collections.samples.models import SampleStatus
from shenban.product.errors import FieldError, ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.grants.models import DataOrigin
from shenban.product.scenes.models import Revision

AnnotationStatus = Literal["draft", "submitted", "approved", "returned"]
AnnotationType = Literal["substitution", "omission", "addition", "other"]
SampleSource = Literal["collection", "expression", "assessment"]
SamplePurpose = Literal["service", "recognition_adaptation"]
ReviewDecision = Literal["approve", "return"]


def invalid(field: str, message: str) -> ProductError:
    return ProductError(
        422, "VALIDATION_FAILED", message, (FieldError(field=field, code="INVALID_FIELD", message=message),)
    )


def cleaned(value: str, field: str, maximum: int, *, required: bool) -> str | None:
    result = normalize("NFC", value).strip()
    if len(result) > maximum or any(0xD800 <= ord(char) <= 0xDFFF or char == "\x00" for char in result):
        raise invalid(field, f"请输入不超过{maximum}字的有效文字")
    if required and not result:
        raise invalid(field, "请填写此字段")
    return result or None


class SaveAnnotation(FrozenModel):
    confirmed_text: str
    types: Annotated[tuple[AnnotationType, ...], Field(max_length=4)]
    note: str | None = None
    action: Literal["save", "submit"]
    expected_revision: Revision | None = None
    inference_id: UUID | None = None

    @field_validator("confirmed_text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        return cleaned(value, "confirmedText", 100, required=True) or ""

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: str | None) -> str | None:
        return cleaned(value, "note", 1000, required=False) if value is not None else None

    @field_validator("types")
    @classmethod
    def unique_types(cls, value: tuple[AnnotationType, ...]) -> tuple[AnnotationType, ...]:
        if len(set(value)) != len(value):
            raise invalid("types", "每种错误类型只能选择一次")
        return tuple(sorted(value))

    @model_validator(mode="after")
    def other_requires_note(self) -> Self:
        if "other" in self.types and self.note is None:
            raise invalid("note", "选择其他类型时请填写说明")
        return self


class ReviewAnnotation(FrozenModel):
    revision: Revision
    decision: ReviewDecision
    reason: str | None = None

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        return cleaned(value, "reason", 1000, required=False) if value is not None else None

    @model_validator(mode="after")
    def return_requires_reason(self) -> Self:
        if self.decision == "return" and self.reason is None:
            raise invalid("reason", "退回标注时请填写理由")
        return self


class AnnotationRevision(FrozenModel):
    annotation_id: UUID
    revision: Revision
    child_id: UUID
    sample_id: UUID
    org_id: UUID
    inference_id: UUID | None
    confirmed_text: str
    types: tuple[AnnotationType, ...]
    note: str | None
    status: AnnotationStatus
    author_id: UUID
    reviewer_id: UUID | None
    review_reason: str | None
    created_at: AwareDatetime
    reviewed_at: AwareDatetime | None
    approval_event_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)


class Segment(FrozenModel):
    start_ms: Annotated[StrictInt, Field(ge=0)]
    end_ms: Annotated[StrictInt, Field(gt=0)]
    phoneme: Annotated[str, Field(min_length=1, max_length=32)]

    @model_validator(mode="after")
    def increasing(self) -> Self:
        if self.end_ms <= self.start_ms or not self.phoneme.strip():
            raise ValueError("音素片段必须具有有效标签和递增时间范围")
        return self


class Inference(FrozenModel):
    inference_id: UUID
    session_id: UUID | None
    model_version_id: Annotated[str, Field(min_length=1)]
    model_kind: Literal["general", "personal", "unknown"]
    raw_text: str
    confidence: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] | None
    segments: tuple[Segment, ...]
    created_at: AwareDatetime


class MediaAccess(FrozenModel):
    status: Literal["available", "forbidden", "missing", "expired", "unavailable"]
    metadata_path: str | None = None
    media_path: str | None = None
    duration_ms: int | None = None


class SampleSummary(FrozenModel):
    sample_id: UUID
    child_id: UUID
    source: SampleSource
    data_origin: DataOrigin
    collection_id: UUID | None
    assessment_id: UUID | None
    item_id: UUID | None
    attempt_id: UUID | None
    created_at: AwareDatetime
    annotation_status: AnnotationStatus | None = None


class Sample(SampleSummary):
    recording_id: UUID
    purpose: SamplePurpose
    confirmed: bool | None
    quality_status: SampleStatus | None


class SampleDetail(FrozenModel):
    sample: Sample
    org_id: UUID
    inferences: tuple[Inference, ...]
    inference_status: Literal["ready", "pending", "unavailable"]
    annotations: tuple[AnnotationRevision, ...]
    media_access: MediaAccess
    current_revision: Revision | None
    can_edit: bool
    can_review: bool
