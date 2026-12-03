from typing import Annotated, Final, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, StringConstraints, model_validator

from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.ops_models.contracts import Digest, Environment, Measure, PositiveCount
from shenban.product.scenes.models import Revision

Ratio = Annotated[StrictInt, Field(ge=0, le=100)]
TargetRatio = Annotated[StrictInt, Field(ge=1, le=100)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
State = Literal[
    "pending_review",
    "approved",
    "rejected",
    "deploying",
    "promoting",
    "canary",
    "full",
    "rolling_back",
    "rolled_back",
    "rollback_failed",
    "deployment_failed",
]
OperationStatus = Literal["pending_dispatch", "accepted", "applied", "failed", "unknown"]
DeploymentResult = Literal["accepted", "applied", "failed", "not_found"]
Action = Literal["promote", "rollback"]
RELEASE_STATE_CHANGED: Final = "release.state_changed"


class CreateRelease(FrozenModel):
    model_version_id: UUID
    baseline_deployment_id: UUID
    evidence_snapshot_id: UUID
    environment: Environment


class ReviewRelease(FrozenModel):
    decision: Literal["approve", "reject"]
    reason: Reason | None = None
    gate_evidence_ids: Annotated[tuple[UUID, ...], Field(max_length=10)] = ()
    expected_revision: Revision

    @model_validator(mode="after")
    def rejection_reason(self) -> Self:
        if self.decision == "reject" and self.reason is None:
            raise ValueError("驳回发布申请须填写理由")
        if len(set(self.gate_evidence_ids)) != len(self.gate_evidence_ids):
            raise ValueError("不得重复提交证据")
        return self


class Promote(FrozenModel):
    target_ratio: TargetRatio
    health_evidence_id: UUID
    expected_revision: Revision


class Rollback(FrozenModel):
    baseline_deployment_id: UUID
    reason: Reason
    expected_revision: Revision


class ReleasePolicy(FrozenModel):
    policy_version_id: UUID
    ratio_steps: Annotated[tuple[TargetRatio, ...], Field(min_length=2, max_length=100)]
    min_observation_seconds: PositiveCount
    minimum_health_requests: PositiveCount
    maximum_p95_ms: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    maximum_failure_rate: Annotated[float, Field(ge=0, lt=1, allow_inf_nan=False)]
    metric_key: Literal["cer", "wer", "mean_absolute_error", "mean_opinion_score"]
    evaluation_limit: Measure
    minimum_evaluation_samples: PositiveCount
    valid_until: AwareDatetime

    @model_validator(mode="after")
    def ordered_steps(self) -> Self:
        if self.ratio_steps != tuple(sorted(set(self.ratio_steps))) or self.ratio_steps[-1] != 100:
            raise ValueError("放量步骤须严格递增且以全量结束")
        return self


class Gate(FrozenModel):
    evidence_id: UUID
    kind: Literal["quality", "safety", "consent", "rollback"]
    result: Literal["passed", "failed", "unknown"]
    verified_at: AwareDatetime
    expires_at: AwareDatetime


class Evidence(FrozenModel):
    environment: Environment
    evidence_snapshot_id: UUID
    model_version_id: UUID
    artifact_hash: Digest
    dataset_version_ids: Annotated[tuple[UUID, ...], Field(min_length=1, max_length=50)]
    consent_snapshot_id: UUID
    evaluation_report_id: UUID
    baseline_deployment_id: UUID
    policy: ReleasePolicy
    gates: Annotated[tuple[Gate, ...], Field(min_length=4, max_length=4)]
    recorded_at: AwareDatetime

    @model_validator(mode="after")
    def distinct_evidence(self) -> Self:
        if (
            len({item.evidence_id for item in self.gates}) != 4
            or len({item.kind for item in self.gates}) != 4
            or len(set(self.dataset_version_ids)) != len(self.dataset_version_ids)
        ):
            raise ValueError("发布证据或数据版本重复")
        return self


class EvidenceQuery(FrozenModel):
    org_id: UUID
    actor_id: UUID
    release: CreateRelease


class EvidenceReceipt(FrozenModel):
    query: EvidenceQuery
    snapshot: Evidence
    dataset_uses_current: bool
    baseline_ready: bool
    artifact_present: bool


class Release(FrozenModel):
    release_id: UUID
    org_id: UUID
    evidence: Evidence
    submitter_id: UUID
    reviewer_id: UUID | None = None
    review_reason: Reason | None = None
    reviewed_at: AwareDatetime | None = None
    state: State
    ratio: Ratio
    traffic_known: bool
    deployment_id: UUID | None = None
    traffic_confirmed_at: AwareDatetime | None = None
    deployment_operation_id: UUID | None = None
    revision: Revision
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ReleaseStatePayload(FrozenModel):
    org_id: UUID
    state: State


class ReleaseStateEvent(FrozenModel):
    event_id: UUID
    type: Literal["release.state_changed"] = RELEASE_STATE_CHANGED
    resource_id: UUID
    resource_version: Revision
    occurred_at: AwareDatetime


class ReleaseDetail(Release):
    state_change_event: ReleaseStateEvent | None = Field(default=None, exclude_if=lambda value: value is None)
    promotion_issue: Literal["RELEASE_SOURCES_BLOCKED"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class HealthQuery(FrozenModel):
    org_id: UUID
    actor_id: UUID
    release_id: UUID
    environment: Environment
    health_evidence_id: UUID
    baseline_deployment_id: UUID
    model_version_id: UUID
    current_ratio: Ratio


class HealthReceipt(FrozenModel):
    query: HealthQuery
    observed_start: AwareDatetime
    observed_end: AwareDatetime
    valid_until: AwareDatetime
    included_requests: PositiveCount
    failed_requests: Annotated[StrictInt, Field(ge=0)]
    p95_ms: Measure
    latency_samples: PositiveCount
    latency_method: Literal["per_request_nearest_rank"]
    source_checks_passed: bool


class BaselineQuery(FrozenModel):
    org_id: UUID
    actor_id: UUID
    environment: Environment
    baseline_deployment_id: UUID
    release_id: UUID


class BaselineReceipt(FrozenModel):
    query: BaselineQuery
    available: bool
    recovery_authorized: bool
    valid_until: AwareDatetime


class DeploymentCommand(FrozenModel):
    deployment_operation_id: UUID
    org_id: UUID
    actor_id: UUID
    release_id: UUID
    environment: Environment
    action: Action
    model_version_id: UUID
    artifact_hash: Digest
    baseline_deployment_id: UUID
    evidence_snapshot_id: UUID
    policy_version_id: UUID
    expected_ratio: Ratio
    target_ratio: Ratio
    health_evidence_id: UUID | None = None
    reason: Reason | None = None


class DeploymentObservation(FrozenModel):
    result: DeploymentResult
    observed_at: AwareDatetime
    deployment_id: UUID | None = None
    observed_ratio: Ratio | None = None
    baseline_restored: bool | None = None


class DeploymentReceipt(DeploymentObservation):
    command: DeploymentCommand

    def observation(self) -> DeploymentObservation:
        return DeploymentObservation(
            result=self.result,
            observed_at=self.observed_at,
            deployment_id=self.deployment_id,
            observed_ratio=self.observed_ratio,
            baseline_restored=self.baseline_restored,
        )


class DeploymentRequest(FrozenModel):
    actor_id: UUID
    command: DeploymentCommand


class DeploymentOperation(FrozenModel):
    deployment_operation_id: UUID
    release_id: UUID
    action: Action
    target_ratio: Ratio
    status: OperationStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime
    received_at: AwareDatetime | None = None
    observation: DeploymentObservation | None = Field(default=None, exclude_if=lambda value: value is None)
    dispatch_error: Literal["RELEASE_SOURCES_BLOCKED"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
