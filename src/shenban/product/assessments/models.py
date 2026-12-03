import unicodedata
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field, StrictBool, StrictInt, field_validator

from shenban.product.assessment_scales.models import AssessmentType, ScaleSnapshot
from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.scenes.models import normalized_text

AssessmentStatus = Literal["pending", "in_progress", "paused", "completed", "cancelled"]
AssessmentAction = Literal["start", "pause", "resume", "cancel"]
AssessmentReason = Annotated[str, BeforeValidator(normalized_text), Field(min_length=1, max_length=1000)]
Revision = Annotated[int, Field(strict=True, ge=1)]


def safe_text(value: str | None) -> str | None:
    if value is not None and ("\x00" in value or any(0xD800 <= ord(character) <= 0xDFFF for character in value)):
        raise ValueError("文字含有无法保存的字符")
    return value


class CreateAssessment(ApiModel):
    child_id: UUID
    type: AssessmentType
    scale_version_id: UUID
    reason: AssessmentReason = Field(repr=False)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        safe_text(value)
        return value


class TransitionAssessment(ApiModel):
    action: AssessmentAction
    expected_revision: Revision
    reason: AssessmentReason | None = Field(default=None, repr=False)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        return safe_text(value)


class Assessment(ApiModel):
    assessment_id: UUID
    child_id: UUID
    org_id: UUID
    type: AssessmentType
    scale_version_id: UUID
    scale_title: str
    scale_kind: Literal["demonstration", "professional"]
    reason: str = Field(repr=False)
    status: AssessmentStatus
    cursor: UUID | None
    revision: Revision
    created_by: UUID
    created_at: AwareDatetime
    updated_at: AwareDatetime
    cancel_reason: str | None = Field(default=None, repr=False)
    report_id: UUID | None = None


class AssessmentAnswer(ApiModel):
    assessment_id: UUID
    question_id: UUID
    score: int | None
    observation: str = Field(max_length=2000, repr=False)
    recording_id: UUID | None
    revision: Revision


class CurrentScoring(ApiModel):
    min_score: StrictInt
    max_score: StrictInt
    instructions: str


class AssessmentDetail(ApiModel):
    assessment: Assessment
    answers: tuple[AssessmentAnswer, ...]
    scale_snapshot: ScaleSnapshot | None
    scale_available: bool
    scoring: CurrentScoring | None = None


class AnswerInput(ApiModel):
    expected_revision: Revision
    observation: str = Field(default="", max_length=2000, repr=False)
    score: StrictInt | None = None
    recording_id: UUID | None = None
    advance: StrictBool = False

    @field_validator("observation", mode="before")
    @classmethod
    def normalize_observation(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("观察须为文字")
        normalized = unicodedata.normalize("NFC", value.strip())
        safe_text(normalized)
        return normalized


class AnswerSaved(ApiModel):
    answer: AssessmentAnswer | None
    cursor: UUID | None
    assessment_revision: Revision


def invalid(field: str, message: str) -> ProductError:
    return ProductError(
        422, "VALIDATION_FAILED", message, (FieldError(field=field, code="INVALID_FIELD", message=message),)
    )
