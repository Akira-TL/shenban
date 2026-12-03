import sqlite3
from datetime import datetime

from shenban.product.ops_models.access import Principal, unavailable
from shenban.product.ops_monitoring.alerts import deployment_alert
from shenban.product.ops_releases import store
from shenban.product.ops_releases.contracts import (
    DeploymentOperation,
    DeploymentReceipt,
    OperationStatus,
    Release,
    State,
)


def can_reconcile(current: Release, operation: DeploymentOperation) -> bool:
    return (
        current.deployment_operation_id == operation.deployment_operation_id
        and operation.status != "applied"
        and (operation.status != "failed" or not current.traffic_known)
    )


def block_unsent(
    conn: sqlite3.Connection,
    principal: Principal,
    current: Release,
    operation: DeploymentOperation,
    request_id: str,
    now: datetime,
) -> DeploymentOperation:
    if operation.observation is not None and operation.observation.result != "not_found":
        return operation
    latest = operation.model_copy(
        update={"status": "failed", "dispatch_error": "RELEASE_SOURCES_BLOCKED", "updated_at": now}
    )
    store.update_operation(conn, principal.org_id, latest)
    changed = current.model_copy(
        update={
            "state": "deployment_failed",
            "traffic_known": True,
            "revision": current.revision + 1,
            "updated_at": now,
        }
    )
    store.save(conn, changed, principal.actor_id, "release.operation_failed", request_id)
    return latest


def outcome(
    current: Release,
    operation: DeploymentOperation,
    receipt: DeploymentReceipt | None,
) -> tuple[OperationStatus, State, bool]:
    if receipt is None or receipt.result == "not_found":
        return "unknown", current.state, False
    if receipt.result == "accepted":
        return "accepted", current.state, False
    if receipt.result == "applied":
        state: State = (
            "rolled_back" if operation.action == "rollback" else "full" if operation.target_ratio == 100 else "canary"
        )
        return "applied", state, True
    deployment = current.deployment_id or current.evidence.baseline_deployment_id
    known = receipt.observed_ratio == current.ratio and receipt.deployment_id == deployment
    return "failed", "rollback_failed" if operation.action == "rollback" else "deployment_failed", known


def record(
    conn: sqlite3.Connection,
    principal: Principal,
    current: Release,
    operation: DeploymentOperation,
    receipt: DeploymentReceipt | None,
    request_id: str,
    now: datetime,
) -> DeploymentOperation:
    if not can_reconcile(current, operation):
        return operation
    if receipt is not None and not operation.created_at <= receipt.observed_at <= now:
        receipt = None
    observation = receipt.observation() if receipt is not None else operation.observation
    if receipt is not None and operation.received_at is not None:
        if receipt.observed_at < operation.received_at:
            return operation
        if (
            receipt.observed_at == operation.received_at
            and operation.observation is not None
            and observation != operation.observation
        ):
            raise unavailable()
    if operation.status == "failed" and (receipt is None or receipt.result in ("accepted", "not_found")):
        return operation

    status, state, known = outcome(current, operation, receipt)
    if status == operation.status and observation == operation.observation and known == current.traffic_known:
        return operation
    latest = operation.model_copy(
        update={
            "status": status,
            "updated_at": now,
            "received_at": receipt.observed_at if receipt is not None else operation.received_at,
            "observation": observation,
        }
    )
    store.update_operation(conn, principal.org_id, latest)
    if status in ("unknown", "failed", "applied"):
        deployment_alert(
            conn,
            principal.org_id,
            operation.deployment_operation_id,
            current.evidence.model_version_id,
            current.evidence.environment,
            rollback=operation.action == "rollback",
            now=now,
            recovered=status == "applied",
        )
    if state != current.state or known != current.traffic_known:
        changed = current.model_copy(
            update={
                "state": state,
                "traffic_known": known,
                "revision": current.revision + 1,
                "updated_at": now,
                "traffic_confirmed_at": receipt.observed_at if known and receipt else current.traffic_confirmed_at,
                "ratio": operation.target_ratio if status == "applied" else current.ratio,
                "deployment_id": receipt.deployment_id if status == "applied" and receipt else current.deployment_id,
            }
        )
        store.save(conn, changed, principal.actor_id, f"release.operation_{status}", request_id)
    return latest
