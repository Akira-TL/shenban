from math import isfinite
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, StringConstraints, model_validator

from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.training_practice.models import AttemptStatus

Reason = Literal[
    "SKIPPED",
    "NO_RECORDING",
    "NO_AUDIO",
    "RECORDING_PROCESSING_FAILED",
    "RECORDING_UNAVAILABLE",
    "MATERIAL_UNAVAILABLE",
    "SCORER_UNAVAILABLE",
    "POLICY_UNAVAILABLE",
    "INSUFFICIENT_SIGNAL",
    "TOO_SHORT",
    "NOISE_DETECTED",
    "MULTIPLE_SPEAKERS",
    "EVIDENCE_UNAVAILABLE",
]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Suggestion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)]
Bound = Annotated[float, Field(allow_inf_nan=False)]
PositiveInt = Annotated[StrictInt, Field(gt=0)]
ErrorCount = Annotated[StrictInt, Field(ge=0, le=(1 << 53) - 1)]


class AttemptRef(FrozenModel):
    training_session_id: UUID
    attempt_id: UUID
    content_version_id: UUID
    item_id: UUID


class InputRef(AttemptRef):
    recording_id: UUID
    recording_revision: PositiveInt
    recording_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    duration_ms: PositiveInt
    kind: Literal["phoneme", "word"]


class Target(FrozenModel):
    target_id: UUID
    label: Label
    suggestion: Suggestion | None = None
    syllable_demo_asset_id: UUID | None = Field(default=None, exclude_if=lambda asset_id: asset_id is None)


class Policy(FrozenModel):
    status: Literal["approved"]
    purpose: Literal["training_feedback"]
    policy_version_id: UUID
    model_version_id: UUID
    model_label: Label
    validation_report_id: UUID
    professional_approval_id: UUID
    issued_by: UUID
    reviewed_by: UUID
    verified_at: AwareDatetime
    valid_until: AwareDatetime
    min_age_years: Annotated[StrictInt, Field(ge=1, le=17)]
    max_age_years: Annotated[StrictInt, Field(ge=1, le=17)]
    scale_label: Label
    scale_min: Bound
    scale_max: Bound
    targets: Annotated[tuple[Target, ...], Field(max_length=30)] = ()
    error_classification_version: UUID | None = Field(default=None, exclude_if=lambda version: version is None)

    @model_validator(mode="after")
    def applicable(self) -> Self:
        if (
            self.verified_at >= self.valid_until
            or self.reviewed_by == self.issued_by
            or self.scale_min >= self.scale_max
            or not isfinite(self.scale_max - self.scale_min)
            or self.min_age_years > self.max_age_years
            or len({item.target_id for item in self.targets}) != len(self.targets)
        ):
            raise ValueError("发音评估批准记录、量表或目标不完整")
        return self


class MaterialRef(FrozenModel):
    content_version_id: UUID
    item_id: UUID
    kind: Literal["phoneme", "word"]


class PolicyReceipt(FrozenModel):
    material: MaterialRef
    policy: Policy | None
    processing_allowed: bool


class EvaluationRequest(FrozenModel):
    source: InputRef
    operation_id: UUID
    policy_version_id: UUID
    model_version_id: UUID


class Segment(FrozenModel):
    target_id: UUID
    start_ms: Annotated[StrictInt, Field(ge=0)]
    end_ms: PositiveInt
    result: Literal["practised", "needs_practice"]

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end_ms <= self.start_ms:
            raise ValueError("片段结束时间必须晚于起点")
        return self


class ErrorBreakdown(FrozenModel):
    classification_version: UUID
    substitution: ErrorCount
    omission: ErrorCount
    addition: ErrorCount


class Evaluation(FrozenModel):
    request: EvaluationRequest
    evaluation_id: UUID
    observed_at: AwareDatetime
    status: Literal["scored", "unscored"]
    score: Bound | None = None
    reason: (
        Literal[
            "NO_AUDIO",
            "INSUFFICIENT_SIGNAL",
            "TOO_SHORT",
            "NOISE_DETECTED",
            "MULTIPLE_SPEAKERS",
            "SCORER_UNAVAILABLE",
        ]
        | None
    ) = None
    segments: Annotated[tuple[Segment, ...], Field(max_length=30)] = ()
    error_breakdown: ErrorBreakdown | None = Field(default=None, exclude_if=lambda breakdown: breakdown is None)

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.status == "scored":
            if self.score is None or self.reason is not None:
                raise ValueError("有效评估须包含实际分数")
        elif self.score is not None or self.reason is None or self.segments or self.error_breakdown is not None:
            raise ValueError("未评分回执须提供原因")
        return self


class Advice(Segment):
    label: Label
    suggestion: Suggestion | None
    syllable_demo_asset_id: UUID | None = None


class ScoredFeedback(FrozenModel):
    evaluation_id: UUID
    evaluated_at: AwareDatetime
    model_version_id: UUID
    model_label: Label
    policy_version_id: UUID
    validation_report_id: UUID
    professional_approval_id: UUID
    scale_min: Bound
    scale_max: Bound
    scale_label: Label
    score: Bound
    segments: tuple[Advice, ...]


class Feedback(AttemptRef):
    attempt_status: AttemptStatus
    recording_id: UUID | None
    recording_duration_ms: PositiveInt | None
    evaluation_status: Literal["scored", "unscored"]
    reason: Reason | None
    can_request_evaluation: bool
    receipt_id: UUID | None = None
    evaluation: ScoredFeedback | None = None
