from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from shenban.product.errors import ApiModel
from shenban.product.overview.models import MetricPeriod
from shenban.product.pronunciation.models import ErrorCount

MissingReason = Literal[
    "ASSESSMENT_UNAVAILABLE",
    "NO_RESULTS",
    "INSUFFICIENT_SAMPLES",
    "INCOMPARABLE_VERSIONS",
]
MetricReason = Literal["NO_RESULTS", "INSUFFICIENT_SAMPLES"]
ErrorReason = Literal["ERROR_TYPES_UNAVAILABLE", "NO_RESULTS", "INSUFFICIENT_SAMPLES"]
ErrorKind = Literal["substitution", "omission", "addition"]
Finite = Annotated[float, Field(allow_inf_nan=False)]
Ratio = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class AnalysisExample(ApiModel):
    attempt_id: UUID
    item_id: UUID
    content_version_id: UUID
    item_label: str
    submitted_at: AwareDatetime
    status: Literal["unscored", "scored"] = "unscored"
    original_audio_url: str | None
    reference_audio_url: str | None = None
    synthetic_reference_text: str | None = Field(default=None, exclude_if=lambda value: value is None)


class AnalysisVersion(ApiModel):
    analysis_version: UUID
    calculation_version: Literal["arithmetic_mean_per_recording"] = "arithmetic_mean_per_recording"
    model_label: str
    algorithm_version: UUID
    policy_version_id: UUID
    validation_report_id: UUID
    professional_approval_id: UUID
    analysis_approval_id: UUID
    sample_count: Annotated[int, Field(gt=0)]
    latest_evaluated_at: AwareDatetime


class PracticeScore(ApiModel):
    value: Finite | None
    scale_label: str
    scale_min: Finite
    scale_max: Finite
    minimum_samples: Annotated[int, Field(gt=0)]
    reason: MetricReason | None


class PhonemeMetric(ApiModel):
    phoneme: str
    value: Ratio | None
    sample_count: Annotated[int, Field(ge=0)]
    needs_practice_count: Annotated[int, Field(ge=0)] | None
    minimum_samples: Annotated[int, Field(gt=0)]
    reason: MetricReason | None


class ErrorMetric(ApiModel):
    kind: ErrorKind
    count: ErrorCount | None
    sample_count: Annotated[int, Field(ge=0)]
    minimum_samples: Annotated[int, Field(gt=0)]


class ChildAnalysis(ApiModel):
    child_id: UUID
    today: date
    period: MetricPeriod
    updated_at: AwareDatetime
    phonemes: tuple[PhonemeMetric, ...] = ()
    errors: tuple[ErrorMetric, ...] = ()
    error_reason: ErrorReason | None = "ERROR_TYPES_UNAVAILABLE"
    error_classification_version: UUID | None = Field(default=None, exclude_if=lambda version: version is None)
    sample_count: Annotated[int, Field(ge=0)] = 0
    confidence: None = None
    algorithm_version: UUID | None = None
    analysis_version: UUID | None = None
    versions: tuple[AnalysisVersion, ...] = ()
    score: PracticeScore | None = None
    reason: MissingReason | None = "ASSESSMENT_UNAVAILABLE"
    examples: tuple[AnalysisExample, ...]
