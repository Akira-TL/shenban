from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, model_validator

from shenban.product.expression_sessions.models import FrozenModel

Family = Literal["general_asr", "personal_asr", "pronunciation", "tts"]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Environment = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]
BoundedText = Annotated[str, Field(min_length=1, max_length=200)]
Count = Annotated[StrictInt, Field(ge=0)]
PositiveCount = Annotated[StrictInt, Field(ge=1)]
Measure = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Metric(FrozenModel):
    key: Literal[
        "cer", "exact_matches", "real_time_factor", "wer", "p95_ms", "mean_absolute_error", "mean_opinion_score"
    ]
    value: Measure
    unit: Literal["ratio", "samples", "milliseconds", "points"]
    sample_count: PositiveCount
    numerator: Count | None = None
    denominator: PositiveCount | None = None

    @model_validator(mode="after")
    def coherent(self) -> Self:
        expected = {
            "cer": "ratio",
            "wer": "ratio",
            "exact_matches": "samples",
            "real_time_factor": "ratio",
            "p95_ms": "milliseconds",
            "mean_absolute_error": "points",
            "mean_opinion_score": "points",
        }
        if self.unit != expected[self.key]:
            raise ValueError("指标与单位不一致")
        if self.key in ("cer", "wer") and (
            self.numerator is None
            or self.denominator is None
            or abs(self.value - self.numerator / self.denominator) > 1e-8
        ):
            raise ValueError("编辑错误率与分子分母不一致")
        if self.key == "exact_matches" and (not self.value.is_integer() or self.value > self.sample_count):
            raise ValueError("整句匹配数量超出评测样本")
        return self


class Evaluation(FrozenModel):
    evaluation_report_id: UUID
    dataset_version: BoundedText
    population: BoundedText
    split: Literal["validation", "test"]
    normalization_version: BoundedText
    protocol_version: BoundedText
    cohort_ref: BoundedText
    source_ref: BoundedText
    sample_count: PositiveCount
    speaker_count: PositiveCount | None = None
    metrics: Annotated[tuple[Metric, ...], Field(min_length=1, max_length=20)]
    measured_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def unique_metrics(self) -> Self:
        if len({item.key for item in self.metrics}) != len(self.metrics):
            raise ValueError("评测指标重复")
        if any(item.sample_count > self.sample_count for item in self.metrics):
            raise ValueError("指标样本量超过评测总量")
        return self

    def comparable_key(self) -> tuple[object, ...]:
        return (
            self.dataset_version,
            self.population,
            self.split,
            self.normalization_version,
            self.protocol_version,
            self.cohort_ref,
            self.sample_count,
            self.speaker_count,
            tuple(sorted((item.key, item.unit, item.sample_count, item.denominator) for item in self.metrics)),
        )


class ModelVersion(FrozenModel):
    model_id: UUID
    version_id: UUID
    family: Family
    version: BoundedText
    scope: Literal["research", "governed"]
    artifact_ref: BoundedText
    artifact_hash: Digest | None = None
    artifact_status: Literal["present", "unverified", "verified"]
    dataset_version_ids: tuple[UUID, ...] = ()
    evaluations: Annotated[tuple[Evaluation, ...], Field(max_length=50)]

    @model_validator(mode="after")
    def source_bound(self) -> Self:
        if len({item.evaluation_report_id for item in self.evaluations}) != len(self.evaluations):
            raise ValueError("评测标识重复")
        if len(set(self.dataset_version_ids)) != len(self.dataset_version_ids):
            raise ValueError("数据集版本重复")
        if self.scope == "governed" and (
            self.artifact_hash is None
            or self.artifact_status != "verified"
            or not self.dataset_version_ids
            or not self.evaluations
        ):
            raise ValueError("治理候选缺少经核对的工件、数据集或评测")
        if self.scope == "research" and self.artifact_status == "verified":
            raise ValueError("研究工件仅保留研究来源")
        return self


class CatalogQuery(FrozenModel):
    org_id: UUID
    actor_id: UUID
    family: Family | None = None
    version_ids: Annotated[tuple[UUID, ...], Field(max_length=2)] = ()


class CatalogReceipt(FrozenModel):
    query: CatalogQuery
    models: Annotated[tuple[ModelVersion, ...], Field(max_length=500)]


class EvaluationPair(FrozenModel):
    first_report_id: UUID
    second_report_id: UUID
    split: Literal["validation", "test"]


class Catalog(FrozenModel):
    versions: tuple[ModelVersion, ...]
    registry_status: Literal["available", "unconfigured", "unavailable"]
    research_status: Literal["available", "unavailable"]
    total_count: Count
    comparable: bool | None = None
    comparable_reason: str | None = None
    evaluation_pairs: tuple[EvaluationPair, ...] = ()
