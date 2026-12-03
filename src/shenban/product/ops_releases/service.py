from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.ops_models.access import Principal, denied, require, transaction
from shenban.product.ops_monitoring.alerts import deployment_alert
from shenban.product.ops_releases import evidence, store
from shenban.product.ops_releases.contracts import (
    BaselineQuery,
    CreateRelease,
    DeploymentCommand,
    DeploymentOperation,
    DeploymentReceipt,
    HealthQuery,
    OperationStatus,
    Promote,
    Release,
    ReviewRelease,
    Rollback,
    State,
)


class Releases:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        store.initialize(access.settings)

    def create(
        self,
        session: ActiveSession,
        org: str | None,
        body: CreateRelease,
        key: UUID,
        request_id: str,
    ) -> Release:
        digest = secret_digest(f"release.create:{body.model_dump_json()}")
        with transaction(self.access.settings) as conn:
            principal = require(conn, self.access, session, org, "ops.releases.submit", production=True)
            previous = store.prior(conn, principal, key, digest)
        if previous is not None:
            return Release.model_validate_json(previous)
        snapshot = evidence.release_evidence(principal, body, self.access.clock())
        with transaction(self.access.settings, write=True) as conn:
            require(conn, self.access, session, str(principal.org_id), "ops.releases.submit", production=True)
            previous = store.prior(conn, principal, key, digest)
            if previous is not None:
                return Release.model_validate_json(previous)
            now = self.access.clock()
            if not evidence.active(snapshot, now):
                raise evidence.blocked("发布证据已过期，请获取有效证据")
            value = Release(
                release_id=uuid4(),
                org_id=principal.org_id,
                evidence=snapshot,
                submitter_id=principal.actor_id,
                state="pending_review",
                revision=1,
                ratio=0,
                traffic_known=True,
                created_at=now,
                updated_at=now,
            )
            store.save(conn, value, principal.actor_id, "release.submitted", request_id)
            store.remember(conn, principal, key, digest, value)
            return value

    def review(
        self,
        session: ActiveSession,
        org: str | None,
        release_id: UUID,
        body: ReviewRelease,
        key: UUID,
        request_id: str,
    ) -> Release:
        digest = secret_digest(f"release.review:{release_id}:{body.model_dump_json()}")
        with transaction(self.access.settings) as conn:
            principal = require(conn, self.access, session, org, "ops.releases.review", production=True)
            prior = store.prior(conn, principal, key, digest)
            current = store.read(conn, principal.org_id, release_id)
        if prior is not None:
            return Release.model_validate_json(prior)
        self.reviewable(current, principal, body.expected_revision)
        approve = body.decision == "approve"
        if approve:
            snapshot = evidence.revalidate(principal, current, self.access.clock())
            if set(body.gate_evidence_ids) != {item.evidence_id for item in snapshot.gates}:
                raise evidence.blocked("批准须引用申请所绑定的全部当前门禁证据")
        with transaction(self.access.settings, write=True) as conn:
            require(conn, self.access, session, str(principal.org_id), "ops.releases.review", production=True)
            prior = store.prior(conn, principal, key, digest)
            if prior is not None:
                return Release.model_validate_json(prior)
            current = store.read(conn, principal.org_id, release_id)
            self.reviewable(current, principal, body.expected_revision)
            now = self.access.clock()
            if approve and not evidence.active(current.evidence, now):
                raise evidence.blocked("发布证据已过期，请重新提交")
            state = "approved" if approve else "rejected"
            result = current.model_copy(
                update={
                    "reviewer_id": principal.actor_id,
                    "review_reason": body.reason,
                    "reviewed_at": now,
                    "state": state,
                    "revision": current.revision + 1,
                    "updated_at": now,
                }
            )
            store.save(conn, result, principal.actor_id, f"release.{state}", request_id)
            store.remember(conn, principal, key, digest, result)
            return result

    @staticmethod
    def reviewable(value: Release, reviewer: Principal, expected: int) -> None:
        if reviewer.actor_id == value.submitter_id:
            raise denied()
        store.expected(value, expected)
        if value.state != "pending_review":
            raise evidence.blocked("只有待审核申请可以处理")

    def schedule(
        self,
        session: ActiveSession,
        org: str | None,
        release_id: UUID,
        body: Promote | Rollback,
        key: UUID,
        request_id: str,
    ) -> DeploymentOperation:
        action = "promote" if isinstance(body, Promote) else "rollback"
        digest = secret_digest(f"release.{action}:{release_id}:{body.model_dump_json()}")
        with transaction(self.access.settings) as conn:
            principal = require(conn, self.access, session, org, "ops.releases.execute", production=True)
            prior = store.prior(conn, principal, key, digest)
            current = store.read(conn, principal.org_id, release_id)
            if prior is not None:
                original = DeploymentOperation.model_validate_json(prior)
                return store.operation(conn, principal.org_id, original.deployment_operation_id)[1]
        self.executable(current, body, principal)
        source = current.evidence
        now = self.access.clock()
        health_id, reason = None, None
        if isinstance(body, Promote):
            evidence.revalidate(principal, current, now)
            observed = evidence.health(
                principal,
                current,
                HealthQuery(
                    org_id=principal.org_id,
                    actor_id=principal.actor_id,
                    release_id=release_id,
                    environment=source.environment,
                    health_evidence_id=body.health_evidence_id,
                    baseline_deployment_id=source.baseline_deployment_id,
                    model_version_id=source.model_version_id,
                    current_ratio=current.ratio,
                ),
                now,
            )
            valid_until, target, health_id = observed.valid_until, body.target_ratio, body.health_evidence_id
            next_state = "deploying" if current.ratio == 0 else "promoting"
        else:
            ready = evidence.baseline(
                principal,
                BaselineQuery(
                    org_id=principal.org_id,
                    actor_id=principal.actor_id,
                    release_id=release_id,
                    environment=source.environment,
                    baseline_deployment_id=body.baseline_deployment_id,
                ),
                now,
            )
            valid_until, target, reason = ready.valid_until, 0, body.reason
            next_state = "rolling_back"
        with transaction(self.access.settings, write=True) as conn:
            require(conn, self.access, session, str(principal.org_id), "ops.releases.execute", production=True)
            prior = store.prior(conn, principal, key, digest)
            if prior is not None:
                original = DeploymentOperation.model_validate_json(prior)
                return store.operation(conn, principal.org_id, original.deployment_operation_id)[1]
            current = store.read(conn, principal.org_id, release_id)
            self.executable(current, body, principal)
            latest = self.access.clock()
            if valid_until <= latest or (action == "promote" and not evidence.active(source, latest)):
                raise evidence.blocked("执行前证据已过期，请重新核对")
            collision = conn.execute(
                "SELECT 1 FROM product_ops_releases WHERE org_id=? AND environment=? AND release_id<>? "
                "AND json_extract(current_json,'$.state') IN ('deploying','promoting','rolling_back')",
                (str(principal.org_id), source.environment, str(release_id)),
            ).fetchone()
            if collision:
                raise evidence.blocked("该环境还有其他待确认的流量操作")
            identifier = uuid4()
            command = DeploymentCommand(
                deployment_operation_id=identifier,
                org_id=principal.org_id,
                actor_id=principal.actor_id,
                release_id=release_id,
                environment=source.environment,
                action=action,
                model_version_id=source.model_version_id,
                artifact_hash=source.artifact_hash,
                baseline_deployment_id=source.baseline_deployment_id,
                evidence_snapshot_id=source.evidence_snapshot_id,
                policy_version_id=source.policy.policy_version_id,
                expected_ratio=current.ratio,
                target_ratio=target,
                health_evidence_id=health_id,
                reason=reason,
            )
            operation = DeploymentOperation(
                deployment_operation_id=identifier,
                release_id=release_id,
                action=action,
                target_ratio=target,
                status="pending_dispatch",
                created_at=latest,
                updated_at=latest,
            )
            reserved = current.model_copy(
                update={
                    "state": next_state,
                    "revision": current.revision + 1,
                    "updated_at": latest,
                    "traffic_known": False,
                    "deployment_operation_id": identifier,
                }
            )
            store.save(conn, reserved, principal.actor_id, f"release.{action}_requested", request_id)
            conn.execute(
                "INSERT INTO product_ops_deployments VALUES (?,?,?,?,?)",
                (
                    str(principal.org_id),
                    str(identifier),
                    str(release_id),
                    command.model_dump_json(),
                    operation.model_dump_json(),
                ),
            )
            store.remember(conn, principal, key, digest, operation)
        return self.process(session, principal, command, request_id, submit=True)

    @staticmethod
    def executable(value: Release, body: Promote | Rollback, principal: Principal) -> None:
        store.expected(value, body.expected_revision)
        if value.reviewer_id is None or value.reviewer_id == value.submitter_id:
            raise evidence.blocked("申请须完成独立审核")
        if principal.actor_id == value.reviewer_id or principal.actor_id == value.submitter_id:
            raise denied()
        if isinstance(body, Promote):
            if value.state not in ("approved", "canary", "deployment_failed") or not value.traffic_known:
                raise evidence.blocked("当前流量状态无法核验或尚不允许放量")
            next_step = next((item for item in value.evidence.policy.ratio_steps if item > value.ratio), None)
            if body.target_ratio != next_step or value.ratio == 0 and body.target_ratio == 100:
                raise evidence.blocked("目标流量必须是获准的下一放量步骤")
        elif (
            value.state not in ("canary", "full", "rollback_failed", "deployment_failed")
            or (value.traffic_known and value.ratio == 0)
            or body.baseline_deployment_id != value.evidence.baseline_deployment_id
        ):
            raise evidence.blocked("回滚须引用该申请绑定的可用基线及实际流量范围")

    def reconcile(
        self,
        session: ActiveSession,
        org: str | None,
        identifier: UUID,
        request_id: str,
    ) -> DeploymentOperation:
        with transaction(self.access.settings) as conn:
            principal = require(conn, self.access, session, org, "ops.releases.execute", production=True)
            command, operation = store.operation(conn, principal.org_id, identifier)
            release = store.read(conn, principal.org_id, operation.release_id)
            if principal.actor_id in (release.reviewer_id, release.submitter_id):
                raise denied()
            if operation.status in ("applied", "failed"):
                return operation
        return self.process(session, principal, command, request_id, submit=False)

    def process(
        self,
        session: ActiveSession,
        principal: Principal,
        command: DeploymentCommand,
        request_id: str,
        *,
        submit: bool,
    ) -> DeploymentOperation:
        with transaction(self.access.settings) as conn:
            require(conn, self.access, session, str(principal.org_id), "ops.releases.execute", production=True)
        try:
            receipt = evidence.deployment(principal, command, submit=submit)
        except ProductError:
            receipt = None
        with transaction(self.access.settings, write=True) as conn:
            _, operation = store.operation(conn, principal.org_id, command.deployment_operation_id)
            current = store.read(conn, principal.org_id, command.release_id)
            if (
                operation.status in ("applied", "failed")
                or current.deployment_operation_id != command.deployment_operation_id
                or receipt is not None
                and operation.received_at is not None
                and receipt.observed_at < operation.received_at
            ):
                return operation
            now = self.access.clock()
            if receipt is not None and not operation.created_at <= receipt.observed_at <= now:
                receipt = None
            status, state, known = outcome(current, operation, receipt)
            if status == operation.status and receipt is None:
                return operation
            latest = operation.model_copy(
                update={
                    "status": status,
                    "updated_at": now,
                    "received_at": receipt.observed_at if receipt else operation.received_at,
                }
            )
            store.update_operation(conn, principal.org_id, latest)
            if status in ("unknown", "failed", "applied"):
                deployment_alert(
                    conn,
                    principal.org_id,
                    command.deployment_operation_id,
                    command.model_version_id,
                    command.environment,
                    rollback=command.action == "rollback",
                    now=now,
                    recovered=status == "applied",
                )
            if status in ("failed", "applied"):
                fields: dict[str, object] = {
                    "state": state,
                    "traffic_known": known,
                    "revision": current.revision + 1,
                    "updated_at": now,
                    "traffic_confirmed_at": receipt.observed_at if known and receipt else current.traffic_confirmed_at,
                }
                if status == "applied" and receipt is not None:
                    fields.update(ratio=command.target_ratio, deployment_id=receipt.deployment_id)
                changed = current.model_copy(update=fields)
                store.save(conn, changed, principal.actor_id, f"release.operation_{status}", request_id)
            return latest


def outcome(
    current: Release,
    operation: DeploymentOperation,
    receipt: DeploymentReceipt | None,
) -> tuple[OperationStatus, State, bool]:
    if receipt is None:
        return "unknown", current.state, False
    if receipt.result == "applied":
        state: State = (
            "rolled_back" if operation.action == "rollback" else "full" if operation.target_ratio == 100 else "canary"
        )
        return "applied", state, True
    if receipt.result == "accepted":
        return "accepted", current.state, False
    deployment = current.deployment_id or current.evidence.baseline_deployment_id
    known = receipt.observed_ratio == current.ratio and receipt.deployment_id == deployment
    if receipt.result == "not_found" and not known:
        return "unknown", current.state, False
    return "failed", "rollback_failed" if operation.action == "rollback" else "deployment_failed", known
