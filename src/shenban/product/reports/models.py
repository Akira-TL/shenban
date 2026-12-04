import unicodedata
from datetime import date
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, StringConstraints, field_validator, model_validator

from shenban.product.assessment_scales.models import CapabilityMetric
from shenban.product.assessments.models import Revision
from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.overview.models import MetricPeriod

ReportStatus = Literal["draft", "in_review", "returned", "approved", "signed"]
ReportAction = Literal["edit", "submit", "approve", "return", "sign"]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Conclusion = Annotated[str, StringConstraints(min_length=1, max_length=10000)]
Reason = Annotated[str, StringConstraints(min_length=1, max_length=1000)]
ReportMetricKey = Literal["assessmentScore"] | CapabilityMetric


def invalid_field(field: str, message: str) -> ProductError:
    return ProductError(
        422, "VALIDATION_FAILED", message, (FieldError(field=field, code="INVALID_FIELD", message=message),)
    )


def report_text(value: object) -> object:
    if not isinstance(value, str):
        return value
    text = unicodedata.normalize("NFC", value.strip())
    if any(unicodedata.category(char) in ("Cc", "Cs") and char not in "\n\t" for char in text):
        raise ValueError("请删除文本中的无效字符")
    return text


class ReportPeriod(ApiModel):
    start: date
    end: date
    tz: str


class ReportMetric(ApiModel):
    key: ReportMetricKey = "assessmentScore"
    value: float | int
    unit: Literal["score"] = "score"
    sample_count: Revision
    period: MetricPeriod
    calculation_version: str
    updated_at: AwareDatetime
    numerator: StrictInt
    denominator: Revision
    method: Literal["mean", "sum"] | None = Field(default=None, exclude_if=lambda method: method is None)

    @model_validator(mode="after")
    def scoring_method(self) -> Self:
        if (self.key == "assessmentScore") != (self.method is None):
            raise ValueError("报告分项与计分方法不一致")
        if self.method is not None:
            expected = self.sample_count if self.method == "mean" else 1
            if self.denominator != expected or self.value != self.numerator / expected:
                raise ValueError("报告分项与原始计算值不一致")
        return self


class ReportScoreSource(ApiModel):
    scale_id: UUID
    scale_version_id: UUID
    scale_title: str
    version: Revision
    review_ref: UUID
    completed_at: AwareDatetime
    method: Literal["mean", "sum"]
    numerator: StrictInt
    denominator: Revision
    sample_count: Revision


class ReportContent(ApiModel):
    report_id: UUID
    report_version_id: UUID
    child_id: UUID
    org_id: UUID
    assessment_id: UUID
    period: ReportPeriod
    version: Revision
    scores: tuple[ReportMetric, ...]
    score_source: ReportScoreSource
    conclusion: Conclusion | None = None
    author_id: UUID | None = None

    @model_validator(mode="after")
    def unique_score_keys(self) -> Self:
        keys = tuple(score.key for score in self.scores)
        if keys and (keys[0] != "assessmentScore" or len(keys) != len(set(keys))):
            raise ValueError("报告分数须从综合评分开始，并且每个分项唯一")
        return self


class ReportVersion(ReportContent):
    revision: Revision
    status: ReportStatus
    updated_at: AwareDatetime
    submitted_by: UUID | None = None
    reviewed_by: UUID | None = None
    reviewed_at: AwareDatetime | None = None
    signed_by: UUID | None = None
    signed_at: AwareDatetime | None = None
    return_reason: Reason | None = None
    snapshot_hash: Digest | None = None
    notification_event_id: UUID | None = None
    actions: tuple[ReportAction, ...] = ()


class SaveConclusion(ApiModel):
    expected_revision: Revision
    conclusion: Conclusion
    scores_ref: UUID | None = None

    @field_validator("conclusion", mode="before")
    @classmethod
    def normalize_conclusion(cls, value: object) -> object:
        return report_text(value)


class ReviewReport(ApiModel):
    version: Revision
    expected_revision: Revision
    action: Literal["submit", "approve", "return"]
    reason: Reason | None = None

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason(cls, value: object) -> object:
        return report_text(value)

    @model_validator(mode="after")
    def reason_for_return(self) -> Self:
        if (self.action == "return") != (self.reason is not None):
            raise ValueError("退回时须填写理由，其他复核操作无需理由")
        return self


class SignReport(ApiModel):
    version: Revision
    expected_revision: Revision
    snapshot_hash: Digest


class ReportFilters(ApiModel):
    start: date | None = None
    end: date | None = None
    status: ReportStatus | None = None
    cursor: Annotated[str, Field(min_length=1, max_length=2048)] | None = None
    limit: Annotated[int, Field(ge=1, le=100)] = 20

    def validate_period(self) -> None:
        if self.start is not None and self.end is not None and self.start > self.end:
            raise invalid_field("end", "报告查询的结束日期不能早于开始日期")
