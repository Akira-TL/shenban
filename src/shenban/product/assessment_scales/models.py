from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, StrictBool, StrictInt, model_validator

from shenban.product.contents.models import AgeRange, Instant, Label, Positive, Reason, Text
from shenban.product.errors import ApiModel
from shenban.product.grants.models import DataOrigin

AssessmentType = Literal["articulation", "expression_social", "reassessment"]
ScaleKind = Literal["demonstration", "professional"]


class FrozenScaleModel(ApiModel):
    model_config = ConfigDict(frozen=True)


class ScaleVersion(FrozenScaleModel):
    scale_id: UUID
    scale_version_id: UUID
    version: Positive
    title: Label
    type: AssessmentType
    kind: ScaleKind


class ScaleOption(ScaleVersion):
    question_count: Positive


class ScaleQuestion(FrozenScaleModel):
    question_id: UUID
    prompt: Text
    target: Text | None = None
    required: StrictBool


class ScaleSnapshot(ScaleVersion):
    questions: Annotated[tuple[ScaleQuestion, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def unique_questions(self) -> Self:
        if len({question.question_id for question in self.questions}) != len(self.questions):
            raise ValueError("同一量表版本内的题目标识必须唯一")
        return self

    def option(self) -> ScaleOption:
        return ScaleOption(
            scale_id=self.scale_id,
            scale_version_id=self.scale_version_id,
            version=self.version,
            title=self.title,
            type=self.type,
            kind=self.kind,
            question_count=len(self.questions),
        )


class ScaleLicense(FrozenScaleModel):
    license_ref: Label
    rights_holder: Label
    scope: Literal["engineering_demonstration", "professional_assessment"]
    terms: Text
    expires_at: Instant | None = None


class ScaleAggregation(FrozenScaleModel):
    method: Literal["sum", "mean"]
    missing_optional: Literal["exclude", "reject"]


class ScaleScoring(FrozenScaleModel):
    min_score: StrictInt
    max_score: StrictInt
    instructions: Text
    missing_answer_policy: Text
    minimum_sample_count: Positive
    interpretation_limits: Text
    aggregation: ScaleAggregation | None = None

    @model_validator(mode="after")
    def ordered_scores(self) -> Self:
        if self.max_score < self.min_score:
            raise ValueError("评分上限须大于或等于下限")
        return self


class ScaleManifest(FrozenScaleModel):
    snapshot: ScaleSnapshot
    data_origin: DataOrigin
    age_range: AgeRange
    source: Text
    license: ScaleLicense
    created_by: UUID
    scoring: ScaleScoring | None = None

    @model_validator(mode="after")
    def permitted_use(self) -> Self:
        if self.snapshot.kind == "demonstration":
            if self.data_origin != "synthetic" or self.license.scope != "engineering_demonstration":
                raise ValueError("演示量表须使用合成资料和工程演示许可")
            if self.scoring is not None:
                raise ValueError("演示量表不得携带正式计分规则")
        elif self.data_origin != "real" or self.license.scope != "professional_assessment" or self.scoring is None:
            raise ValueError("正式量表须具有真实资料用途、正式评估许可和完整计分规则")
        return self


class ScaleApproval(FrozenScaleModel):
    scale: ScaleManifest
    review_ref: UUID
    review_version: Label
    reviewed_by: UUID
    reviewed_at: Instant
    review_status: Literal["approved"]
    expires_at: Instant

    @model_validator(mode="after")
    def independent_and_ordered(self) -> Self:
        if self.reviewed_by == self.scale.created_by:
            raise ValueError("量表须由作者以外的人员独立审核")
        if self.expires_at <= self.reviewed_at:
            raise ValueError("审核有效期限须晚于审核时间")
        license_expiry = self.scale.license.expires_at
        if license_expiry is not None and self.expires_at > license_expiry:
            raise ValueError("审核有效期不得超过许可的有效期限")
        return self


class ScaleWithdrawal(FrozenScaleModel):
    scale_version_id: UUID
    withdrawn_by: UUID
    reason: Reason


class ScaleWithdrawalReceipt(ScaleWithdrawal):
    withdrawn_at: Instant
