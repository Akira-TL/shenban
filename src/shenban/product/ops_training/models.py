from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StrictInt, StringConstraints, model_validator

from shenban.product.contents.models import Instant
from shenban.product.errors import ApiModel
from shenban.product.ops_datasets.models import Digest, ExpectedRevision, FrozenDataset, Reason

Family = Literal["general_asr", "personal_asr", "pronunciation", "tts"]
RunStatus = Literal["pending_dispatch", "queued", "running", "cancel_requested", "cancelled", "failed", "succeeded"]
SchedulerStatus = Literal["queued", "running", "cancel_requested", "cancelled", "failed", "succeeded"]
InputSplit = Literal["train", "validation"]
Health = Literal["unconfigured", "pending", "available", "unknown"]
CancellationReason = Literal["requested", "inputs_blocked"]
RunName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Commit = Annotated[str, StringConstraints(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")]
Seed = Annotated[StrictInt, Field(ge=0, le=2147483647)]
Counter = Annotated[StrictInt, Field(ge=1, le=2**53 - 1)]
Percent = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]
ErrorCode = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")]


class Parameters(ApiModel):
    epochs: Annotated[StrictInt, Field(ge=1)]
    batch_size: Annotated[StrictInt, Field(ge=1)]
    learning_rate: Annotated[float, Field(gt=0, allow_inf_nan=False)]


class RunCreate(ApiModel):
    project_id: UUID
    name: RunName
    model_family: Family
    train_dataset_version_id: UUID
    validation_dataset_version_id: UUID | None = None
    seed: Seed
    code_commit: Commit
    parameters: Parameters

    @model_validator(mode="after")
    def separate_versions(self) -> Self:
        if self.train_dataset_version_id == self.validation_dataset_version_id:
            raise ValueError("训练和验证须使用不同的冻结版本")
        return self


class RunAction(ExpectedRevision):
    reason: Reason | None = None


class RunInput(ApiModel):
    project_id: UUID
    org_id: UUID
    model_family: Family
    seed: Seed
    code_commit: Commit
    parameters: Parameters
    recipe_ref: UUID
    training_policy_ref: UUID
    training: FrozenDataset
    evaluation_only: FrozenDataset | None

    @model_validator(mode="after")
    def fixed_split(self) -> Self:
        if self.training.split != "train" or (self.evaluation_only and self.evaluation_only.split != "validation"):
            raise ValueError("训练输入和选模输入必须分别绑定训练与验证划分")
        return self


class Binding(ApiModel):
    run_id: UUID
    project_id: UUID
    org_id: UUID
    input_digest: Digest


class Dispatch(ApiModel):
    binding: Binding
    input: RunInput
    parent_run_id: UUID | None = None


class Cancel(ApiModel):
    binding: Binding
    operation_id: UUID


class Artifact(ApiModel):
    artifact_id: UUID
    artifact_hash: Digest
    evaluation_report_id: UUID | None = None


class SchedulerLog(ApiModel):
    sequence: Counter
    occurred_at: Instant
    event: ErrorCode


class SchedulerReceipt(ApiModel):
    binding: Binding
    execution_id: UUID
    sequence: Counter
    status: SchedulerStatus
    occurred_at: Instant
    progress: Percent | None = None
    logs: Annotated[tuple[SchedulerLog, ...], Field(max_length=100)] = ()
    artifact: Artifact | None = None
    error_code: ErrorCode | None = None

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (self.status == "succeeded") != (self.artifact is not None):
            raise ValueError("训练完成状态须绑定实际产物")
        if len({entry.sequence for entry in self.logs}) != len(self.logs):
            raise ValueError("日志序号重复")
        return self


class SchedulerLookup(ApiModel):
    binding: Binding
    result: Literal["found", "not_found"]
    receipt: SchedulerReceipt | None = None

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (self.result == "found") != (self.receipt is not None):
            raise ValueError("调度查询结果与回执不一致")
        return self


class Run(ApiModel):
    run_id: UUID
    parent_run_id: UUID | None
    project_id: UUID
    name: RunName
    input: RunInput
    input_digest: Digest
    status: RunStatus
    scheduler_health: Health
    scheduler_status: SchedulerStatus | None
    observed_at: Instant | None
    progress: Percent | None
    logs: tuple[SchedulerLog, ...]
    artifact: Artifact | None
    error_code: ErrorCode | None
    inputs_blocked: bool
    cancellation_reason: CancellationReason | None = Field(default=None, exclude_if=lambda value: value is None)
    revision: Counter
    created_at: Instant
    updated_at: Instant


class RuntimeSample(ApiModel):
    sample_id: UUID
    speaker_key: Digest
    recording_sha256: Digest
    annotation_revision: Counter
    confirmed_text: str
    audio_path: str


class RuntimeInput(ApiModel):
    binding: Binding
    dataset: FrozenDataset
    purpose: Literal["training", "evaluation_only"]
    samples: tuple[RuntimeSample, ...]


class TrainingProfile(ApiModel):
    model_family: Family
    code_commits: tuple[Commit, ...]
    max_epochs: int
    max_batch_size: int
    max_learning_rate: float


class TrainingOptions(ApiModel):
    scheduler_configured: bool
    evaluation_input_configured: bool
    profiles: tuple[TrainingProfile, ...]
