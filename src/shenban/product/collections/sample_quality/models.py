from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, StrictInt, model_validator

from shenban.product.collections.plans.models import PlanKind
from shenban.product.contents.models import Instant, Label, Locale, Positive, Reason
from shenban.product.errors import ApiModel
from shenban.product.grants.models import DataOrigin

Dbfs = Annotated[float, Field(strict=True, le=0, allow_inf_nan=False)]
Fraction = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]
CheckResult = Literal["pass", "fail", "unknown"]


class QualityPolicy(ApiModel):
    model_config = ConfigDict(frozen=True)

    policy_ref: UUID
    version: Label
    kind: PlanKind
    data_origin: DataOrigin
    locale: Locale
    sample_rate: Positive
    created_by: UUID
    algorithm_version: Literal["pcm16-window-rms-v1"]
    min_duration_ms: Positive
    max_duration_ms: Positive
    min_rms_dbfs: Dbfs
    max_peak_dbfs: Dbfs
    max_noise_floor_dbfs: Dbfs
    max_clipped_fraction: Fraction

    @model_validator(mode="after")
    def ordered_limits(self) -> Self:
        if self.max_duration_ms < self.min_duration_ms:
            raise ValueError("录音时长上限须大于或等于下限")
        if self.max_peak_dbfs < self.min_rms_dbfs:
            raise ValueError("峰值上限须大于或等于均方根下限")
        return self


class QualityPolicyApproval(ApiModel):
    model_config = ConfigDict(frozen=True)

    policy: QualityPolicy
    source_ref: Label = Field(description="由受信录入人员核对的原始质量审核文书引用")
    review_ref: UUID
    review_version: Label
    reviewed_by: UUID
    review_status: Literal["approved"]
    reviewed_at: Instant
    expires_at: Instant

    @model_validator(mode="after")
    def independent_review(self) -> Self:
        if self.reviewed_by == self.policy.created_by:
            raise ValueError("录音质量政策须由作者以外的人员审核")
        if self.expires_at <= self.reviewed_at:
            raise ValueError("审核截止时间须晚于审核时间")
        return self


class QualityPolicyWithdrawal(ApiModel):
    model_config = ConfigDict(frozen=True)

    policy_ref: UUID
    version: Label
    withdrawn_by: UUID
    reason: Reason


class QualityPolicyWithdrawalReceipt(QualityPolicyWithdrawal):
    withdrawn_at: Instant


class QualityChecks(ApiModel):
    model_config = ConfigDict(frozen=True)

    volume: CheckResult
    noise: CheckResult
    duration: CheckResult


class QualityMetrics(ApiModel):
    model_config = ConfigDict(frozen=True)

    duration_ms: Annotated[StrictInt, Field(ge=0)]
    sample_rate: Positive
    rms_dbfs: Dbfs | None
    peak_dbfs: Dbfs | None
    noise_floor_dbfs: Dbfs | None = Field(description="低能量窗口估计的背景声电平，窗口不足或估计功率为零时为空")
    clipped_fraction: Fraction | None


class QualityReport(ApiModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["accepted", "rejected"]
    algorithm_version: str
    reasons: tuple[str, ...]
    checks: QualityChecks
    metrics: QualityMetrics
