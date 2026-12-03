import sqlite3
from datetime import UTC, datetime
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import Role
from shenban.product.identity.store import secret_digest
from shenban.product.ops_models.access import Principal, denied, unavailable
from shenban.product.ops_monitoring.contracts import AlertObservation, AlertStatus, AlertView, ChangeAlert
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_ops_alerts (
    org_id TEXT NOT NULL,
    alert_id TEXT NOT NULL,
    environment TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('monitoring','deployment')),
    source_revision INTEGER NOT NULL,
    observed_json TEXT NOT NULL,
    owner_id TEXT,
    acknowledged_at REAL,
    revision INTEGER NOT NULL CHECK(revision>0),
    PRIMARY KEY(org_id,alert_id)
);
CREATE INDEX IF NOT EXISTS product_ops_alerts_env ON product_ops_alerts(org_id,environment,alert_id);
CREATE TABLE IF NOT EXISTS product_ops_alert_operations (
    org_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    reply_json TEXT NOT NULL,
    PRIMARY KEY(org_id,actor_id,operation_id)
);
"""


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as conn:
        conn.executescript(SCHEMA)


def record(
    conn: sqlite3.Connection, org_id: UUID, item: AlertObservation, source: Literal["monitoring", "deployment"]
) -> None:
    previous = conn.execute(
        "SELECT source,source_revision,observed_json FROM product_ops_alerts WHERE org_id=? AND alert_id=?",
        (str(org_id), str(item.alert_id)),
    ).fetchone()
    if previous is not None:
        original = AlertObservation.model_validate_json(previous[2])
        if previous[0] != source or (
            original.started_at,
            original.rule_version_id,
            original.environment,
            original.operation_id,
            original.model_version_id,
            original.service,
        ) != (
            item.started_at,
            item.rule_version_id,
            item.environment,
            item.operation_id,
            item.model_version_id,
            item.service,
        ):
            raise unavailable()
        if item.source_revision <= original.source_revision:
            if item.source_revision == original.source_revision and item != original:
                raise unavailable()
            return
        if (
            original.state == "resolved"
            or item.observed_at < original.observed_at
            or (original.state == "firing" and item.state == "pending")
        ):
            raise unavailable()
    conn.execute(
        "INSERT INTO product_ops_alerts (org_id,alert_id,environment,source,source_revision,observed_json,revision) "
        "VALUES (?,?,?,?,?,?,1) ON CONFLICT(org_id,alert_id) DO UPDATE SET "
        "source_revision=excluded.source_revision,observed_json=excluded.observed_json,revision=revision+1",
        (str(org_id), str(item.alert_id), item.environment, source, item.source_revision, item.model_dump_json()),
    )


def ingest_monitoring(
    conn: sqlite3.Connection, org_id: UUID, items: tuple[AlertObservation, ...] | None
) -> frozenset[UUID] | None:
    if items is None:
        return None
    conn.execute("SAVEPOINT ops_monitoring_alert_feed")
    try:
        for item in items:
            record(conn, org_id, item, "monitoring")
    except ProductError as error:
        conn.execute("ROLLBACK TO ops_monitoring_alert_feed")
        if error.status != 503:
            raise
        return None
    finally:
        conn.execute("RELEASE ops_monitoring_alert_feed")
    return frozenset(item.alert_id for item in items)


def is_deployment_alert(conn: sqlite3.Connection, org_id: UUID, alert_id: UUID, environment: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM product_ops_alerts WHERE org_id=? AND alert_id=? AND environment=? AND source='deployment'",
            (str(org_id), str(alert_id), environment),
        ).fetchone()
        is not None
    )


def deployment_alert(
    conn: sqlite3.Connection,
    org_id: UUID,
    operation_id: UUID,
    model_version: UUID,
    environment: str,
    *,
    rollback: bool,
    now: datetime,
    recovered: bool = False,
) -> None:
    alert_id = uuid5(operation_id, "deployment-operation-alert")
    row = conn.execute(
        "SELECT observed_json FROM product_ops_alerts WHERE org_id=? AND alert_id=? AND source='deployment'",
        (str(org_id), str(alert_id)),
    ).fetchone()
    before = AlertObservation.model_validate_json(row[0]) if row else None
    if recovered and (before is None or before.state == "resolved"):
        return
    if before is not None and not recovered:
        return
    item = AlertObservation(
        alert_id=alert_id,
        rule_version_id=uuid5(NAMESPACE_URL, "shenban:deployment:operation-result-v1"),
        environment=environment,
        service="deployment",
        model_version_id=model_version,
        operation_id=operation_id,
        severity="critical" if rollback else "warning",
        state="resolved" if recovered else "firing",
        started_at=before.started_at if before else now,
        observed_at=now,
        resolved_at=now if recovered else None,
        source_revision=2 if recovered else 1,
    )
    record(conn, org_id, item, "deployment")


def projection(row: sqlite3.Row) -> AlertView:
    item = AlertObservation.model_validate_json(row["observed_json"])
    ack = datetime.fromtimestamp(row["acknowledged_at"], UTC) if row["acknowledged_at"] is not None else None
    state: AlertStatus = "acknowledged" if item.state == "firing" and ack else item.state
    return AlertView(
        observation=item, state=state, owner_id=row["owner_id"], acknowledged_at=ack, revision=row["revision"]
    )


def list_alerts(
    conn: sqlite3.Connection,
    org_id: UUID,
    environment: str,
    published: frozenset[UUID],
) -> tuple[AlertView, ...]:
    rows = conn.execute(
        "SELECT * FROM product_ops_alerts WHERE org_id=? AND environment=?",
        (str(org_id), environment),
    )
    selected = tuple(
        projection(row) for row in rows if row["source"] == "deployment" or UUID(row["alert_id"]) in published
    )
    return tuple(
        sorted(selected, key=lambda item: (item.observation.started_at, item.observation.alert_id), reverse=True)
    )


def change(
    conn: sqlite3.Connection,
    principal: Principal,
    body: ChangeAlert,
    key: UUID,
    environment: str,
    published: frozenset[UUID],
    request_id: str,
    now: datetime,
) -> AlertView:
    org, actor = str(principal.org_id), str(principal.actor_id)
    row = conn.execute(
        "SELECT * FROM product_ops_alerts WHERE org_id=? AND alert_id=? AND environment=?",
        (org, str(body.alert_id), environment),
    ).fetchone()
    if row is None or (row["source"] != "deployment" and body.alert_id not in published):
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前范围可处理的告警")
    digest = secret_digest(f"{environment}:{body.model_dump_json()}")
    previous = conn.execute(
        "SELECT request_digest,reply_json FROM product_ops_alert_operations "
        "WHERE org_id=? AND actor_id=? AND operation_id=?",
        (org, actor, str(key)),
    ).fetchone()
    if previous:
        if previous[0] != digest:
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作编号已用于其他告警处理")
        return AlertView.model_validate_json(previous[1])
    current = projection(row)
    if current.revision != body.expected_revision:
        raise ProductError(409, "REVISION_CONFLICT", "告警记录已更新，请重新读取", current_revision=current.revision)
    expected_state = "firing" if body.action == "ack" else "acknowledged"
    if current.state != expected_state:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "告警当前状态不能执行此操作")
    if body.action == "ack" and body.owner_id != principal.actor_id:
        raise denied()
    owner = str(body.owner_id)
    candidate = conn.execute(
        "SELECT membership_id FROM product_memberships WHERE org_id=? AND user_id=?",
        (org, owner),
    ).fetchone()
    if candidate is None:
        raise denied()
    member = read_member(conn, org, candidate[0], now)
    if (
        member.view.role != Role.SUPPORT
        or member.view.status != "active"
        or org not in member.view.resources
        or "ops.alerts.manage" not in member.view.actions
    ):
        raise denied()
    require_activation(conn, member, now)
    ack = current.acknowledged_at if current.acknowledged_at else now
    result = current.model_copy(
        update={
            "owner_id": body.owner_id,
            "acknowledged_at": ack,
            "revision": current.revision + 1,
            "state": "acknowledged",
        }
    )
    conn.execute(
        "UPDATE product_ops_alerts SET owner_id=?,acknowledged_at=?,revision=? WHERE org_id=? AND alert_id=?",
        (owner, ack.timestamp(), result.revision, org, str(body.alert_id)),
    )
    conn.execute(
        "INSERT INTO product_ops_alert_operations VALUES (?,?,?,?,?)",
        (org, actor, str(key), digest, result.model_dump_json()),
    )
    diff = AuditDiff(fields=("ownerId", "acknowledgedAt"), revision=result.revision)
    conn.execute(
        "INSERT INTO product_audit_events "
        "(audit_id,actor_id,org_id,resource_type,resource_id,action,diff,purpose,request_id,server_time,result) "
        "VALUES (?,?,?,'ops_alert',?,?,?,'service',?,?,'success')",
        (
            str(uuid4()),
            actor,
            org,
            str(body.alert_id),
            f"alert.{body.action}",
            diff.model_dump_json(),
            request_id,
            now.timestamp(),
        ),
    )
    return result
