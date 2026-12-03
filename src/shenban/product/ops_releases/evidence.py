from datetime import datetime

from shenban.product.errors import ProductError
from shenban.product.gateway import GatewayTransport
from shenban.product.ops_models.access import Principal, gateway, unavailable
from shenban.product.ops_models.research import research_versions
from shenban.product.ops_models.routes import governed_models
from shenban.product.ops_releases.contracts import (
    BaselineQuery,
    BaselineReceipt,
    CreateRelease,
    DeploymentCommand,
    DeploymentReceipt,
    DeploymentRequest,
    Evidence,
    EvidenceQuery,
    EvidenceReceipt,
    HealthQuery,
    HealthReceipt,
    Release,
)


def blocked(message: str) -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", message)


def transport_for(principal: Principal) -> GatewayTransport:
    transport = None if principal.research_session else gateway()
    if transport is None:
        raise unavailable()
    return transport


def active(snapshot: Evidence, now: datetime) -> bool:
    return snapshot.recorded_at <= now < snapshot.policy.valid_until and all(
        item.result == "passed" and item.verified_at <= now < item.expires_at for item in snapshot.gates
    )


def release_evidence(principal: Principal, body: CreateRelease, now: datetime) -> Evidence:
    research = research_versions()
    if any(version.version_id == body.model_version_id for version in research):
        raise blocked("该版本属于成人语音研究范围，不能作为发布申请")
    transport = transport_for(principal)
    versions = governed_models(principal, None, (body.model_version_id,))
    if len(versions) != 1:
        raise blocked("该模型缺少经核对的治理产物与评测")
    model = versions[0]
    query = EvidenceQuery(org_id=principal.org_id, actor_id=principal.actor_id, release=body)
    reply = transport.post("release/evidence", query, EvidenceReceipt, verify=True)
    snapshot = reply.snapshot
    if reply.query != query or (
        snapshot.environment,
        snapshot.model_version_id,
        snapshot.artifact_hash,
        snapshot.evidence_snapshot_id,
        snapshot.baseline_deployment_id,
        snapshot.dataset_version_ids,
    ) != (
        body.environment,
        body.model_version_id,
        model.artifact_hash,
        body.evidence_snapshot_id,
        body.baseline_deployment_id,
        model.dataset_version_ids,
    ):
        raise unavailable()
    if not (reply.dataset_uses_current and reply.baseline_ready and reply.artifact_present and active(snapshot, now)):
        raise blocked("当前产物、用途授权、回滚基线或发布门禁未通过")
    evaluation = next(
        (item for item in model.evaluations if item.evaluation_report_id == snapshot.evaluation_report_id), None
    )
    policy = snapshot.policy
    value = next((item for item in evaluation.metrics if item.key == policy.metric_key), None) if evaluation else None
    if (
        evaluation is None
        or evaluation.split != "test"
        or evaluation.dataset_version == "mdsc-prepared-v1"
        or value is None
    ):
        raise blocked("当前模型缺少政策要求的独立测试指标")
    passes = (
        value.value >= policy.evaluation_limit
        if value.key == "mean_opinion_score"
        else (value.value <= policy.evaluation_limit)
    )
    if not passes or value.sample_count < policy.minimum_evaluation_samples:
        raise blocked("独立评测指标或样本量未达到已批准门限")
    return snapshot


def revalidate(principal: Principal, release: Release, now: datetime) -> Evidence:
    source = release.evidence
    verified = release_evidence(
        principal,
        CreateRelease(
            model_version_id=source.model_version_id,
            baseline_deployment_id=source.baseline_deployment_id,
            evidence_snapshot_id=source.evidence_snapshot_id,
            environment=source.environment,
        ),
        now,
    )
    if verified != source:
        raise blocked("证据快照已变化，请针对当前产物重新申请")
    return verified


def health(principal: Principal, release: Release, query: HealthQuery, now: datetime) -> HealthReceipt:
    transport = transport_for(principal)
    receipt = transport.post("release/health", query, HealthReceipt, verify=True)
    policy = release.evidence.policy
    if receipt.query != query:
        raise unavailable()
    if (
        not receipt.source_checks_passed
        or not receipt.observed_start < receipt.observed_end <= now < receipt.valid_until
        or (release.traffic_confirmed_at is not None and receipt.observed_start < release.traffic_confirmed_at)
        or (receipt.observed_end - receipt.observed_start).total_seconds() < policy.min_observation_seconds
        or receipt.included_requests < policy.minimum_health_requests
        or receipt.latency_samples != receipt.included_requests
        or receipt.failed_requests > receipt.included_requests
        or receipt.failed_requests / receipt.included_requests > policy.maximum_failure_rate
        or receipt.p95_ms > policy.maximum_p95_ms
    ):
        raise blocked("当前流量对应的健康证据或观察窗未达到发布门禁")
    return receipt


def baseline(principal: Principal, query: BaselineQuery, now: datetime) -> BaselineReceipt:
    transport = transport_for(principal)
    receipt = transport.post("release/baseline", query, BaselineReceipt, verify=True)
    if receipt.query != query:
        raise unavailable()
    if not receipt.available or not receipt.recovery_authorized or receipt.valid_until <= now:
        raise blocked("回滚基线或当前恢复授权无法核验")
    return receipt


def deployment(
    principal: Principal,
    command: DeploymentCommand,
    *,
    submit: bool,
) -> DeploymentReceipt:
    transport = transport_for(principal)
    operation = "deployment/execute" if submit else "deployment/status"
    query = DeploymentRequest(actor_id=principal.actor_id, command=command)
    result = transport.post(operation, query, DeploymentReceipt, verify=True)
    if result.command != command:
        raise unavailable()
    if result.result == "applied" and (
        result.deployment_id is None
        or result.observed_ratio != command.target_ratio
        or (
            command.action == "rollback"
            and (result.baseline_restored is not True or result.deployment_id != command.baseline_deployment_id)
        )
    ):
        raise unavailable()
    return result
