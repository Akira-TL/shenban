import sqlite3
from datetime import datetime
from uuid import UUID, uuid4, uuid5

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.ops_models.access import Principal
from shenban.product.ops_releases.contracts import (
    RELEASE_STATE_CHANGED,
    DeploymentCommand,
    DeploymentOperation,
    Release,
    ReleaseStateEvent,
    ReleaseStatePayload,
)
from shenban.product.outbox_schema import OUTBOX_SCHEMA

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_ops_releases (
    org_id TEXT NOT NULL,
    release_id TEXT NOT NULL,
    environment TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    current_json TEXT NOT NULL,
    PRIMARY KEY(org_id,release_id)
);
CREATE INDEX IF NOT EXISTS product_ops_releases_order
    ON product_ops_releases(org_id,updated_at DESC,release_id DESC);
CREATE TABLE IF NOT EXISTS product_ops_release_revisions (
    org_id TEXT NOT NULL,
    release_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL,
    PRIMARY KEY(org_id,release_id,revision),
    FOREIGN KEY(org_id,release_id) REFERENCES product_ops_releases
);
CREATE TABLE IF NOT EXISTS product_ops_release_request_keys (
    org_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    request_key TEXT NOT NULL,
    digest TEXT NOT NULL,
    response_json TEXT NOT NULL,
    PRIMARY KEY(org_id,actor_id,request_key)
);
CREATE TABLE IF NOT EXISTS product_ops_deployments (
    org_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    release_id TEXT NOT NULL,
    command_json TEXT NOT NULL,
    status_json TEXT NOT NULL,
    PRIMARY KEY(org_id,operation_id),
    FOREIGN KEY(org_id,release_id) REFERENCES product_ops_releases
);
CREATE TRIGGER IF NOT EXISTS product_ops_release_revision_immutable
    BEFORE UPDATE ON product_ops_release_revisions BEGIN
    SELECT RAISE(ABORT,'release revision is immutable');
END;
"""


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as conn:
        conn.executescript(OUTBOX_SCHEMA + SCHEMA)


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前机构可访问的发布申请或执行记录")


def read(conn: sqlite3.Connection, org_id: UUID, release_id: UUID) -> Release:
    row = conn.execute(
        "SELECT current_json FROM product_ops_releases WHERE org_id=? AND release_id=?",
        (str(org_id), str(release_id)),
    ).fetchone()
    if row is None:
        raise missing()
    result = Release.model_validate_json(row[0])
    if (result.org_id, result.release_id) != (org_id, release_id):
        raise missing()
    return result


def state_change_id(value: Release) -> UUID:
    return uuid5(value.release_id, f"{RELEASE_STATE_CHANGED}:{value.revision}")


def state_change_event(conn: sqlite3.Connection, value: Release) -> ReleaseStateEvent | None:
    row = conn.execute(
        "SELECT r.snapshot_json,o.event_id,o.payload_json FROM product_ops_releases c "
        "JOIN product_ops_release_revisions r USING(org_id,release_id,revision) "
        "JOIN product_outbox o ON o.resource_id=c.release_id AND o.resource_version=c.revision "
        "WHERE c.org_id=? AND c.release_id=? AND c.revision=? AND o.event_id=? AND o.event_type=? "
        "AND o.child_id IS NULL AND o.occurred_at=?",
        (
            str(value.org_id),
            str(value.release_id),
            value.revision,
            str(state_change_id(value)),
            RELEASE_STATE_CHANGED,
            value.updated_at.timestamp(),
        ),
    ).fetchone()
    if row is None:
        return None
    snapshot_json, event_id, payload_json = row
    try:
        snapshot = Release.model_validate_json(snapshot_json)
        payload = ReleaseStatePayload.model_validate_json(payload_json)
    except ValueError:
        return None
    if snapshot != value or (payload.org_id, payload.state) != (value.org_id, value.state):
        return None
    return ReleaseStateEvent(
        event_id=UUID(event_id),
        resource_id=value.release_id,
        resource_version=value.revision,
        occurred_at=value.updated_at,
    )


def expected(value: Release, revision: int) -> None:
    if value.revision != revision:
        raise ProductError(409, "REVISION_CONFLICT", "发布申请已有新版本，请重新读取", current_revision=value.revision)


def save(conn: sqlite3.Connection, result: Release, actor_id: UUID, action: str, request_id: str) -> None:
    org, identifier = str(result.org_id), str(result.release_id)
    current = result.model_dump_json()
    if result.revision == 1:
        conn.execute(
            "INSERT INTO product_ops_releases VALUES (?,?,?,?,?,?,?)",
            (
                org,
                identifier,
                result.evidence.environment,
                str(result.evidence.model_version_id),
                result.revision,
                result.updated_at.timestamp(),
                current,
            ),
        )
    else:
        updated = conn.execute(
            "UPDATE product_ops_releases SET revision=?,updated_at=?,current_json=? "
            "WHERE org_id=? AND release_id=? AND revision=?",
            (result.revision, result.updated_at.timestamp(), current, org, identifier, result.revision - 1),
        ).rowcount
        if updated != 1:
            expected(read(conn, result.org_id, result.release_id), result.revision - 1)
    conn.execute(
        "INSERT INTO product_ops_release_revisions VALUES (?,?,?,?)",
        (org, identifier, result.revision, current),
    )
    diff = AuditDiff(fields=("state", "ratio", "revision"), revision=result.revision)
    conn.execute(
        "INSERT INTO product_audit_events "
        "(audit_id,actor_id,org_id,resource_type,resource_id,action,diff,purpose,request_id,server_time,result) "
        "VALUES (?,?,?,'model_release',?,?,?,'service',?,?,?)",
        (
            str(uuid4()),
            str(actor_id),
            org,
            identifier,
            action,
            diff.model_dump_json(),
            request_id,
            result.updated_at.timestamp(),
            "failed" if action == "release.operation_failed" else "success",
        ),
    )
    conn.execute(
        "INSERT INTO product_outbox "
        "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
        "VALUES (?,?,?,NULL,?,?,json_object('orgId',?,'state',?))",
        (
            str(state_change_id(result)),
            RELEASE_STATE_CHANGED,
            identifier,
            result.revision,
            result.updated_at.timestamp(),
            org,
            result.state,
        ),
    )


def prior(
    conn: sqlite3.Connection,
    principal: Principal,
    key: UUID,
    digest: str,
) -> str | None:
    row = conn.execute(
        "SELECT digest,response_json FROM product_ops_release_request_keys "
        "WHERE org_id=? AND actor_id=? AND request_key=?",
        (str(principal.org_id), str(principal.actor_id), str(key)),
    ).fetchone()
    if row is None:
        return None
    if row[0] != digest:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作编号已用于不同的发布请求")
    return row[1]


def remember(
    conn: sqlite3.Connection,
    principal: Principal,
    key: UUID,
    digest: str,
    result: Release | DeploymentOperation,
) -> None:
    conn.execute(
        "INSERT INTO product_ops_release_request_keys VALUES (?,?,?,?,?)",
        (str(principal.org_id), str(principal.actor_id), str(key), digest, result.model_dump_json()),
    )


def operation(
    conn: sqlite3.Connection,
    org_id: UUID,
    identifier: UUID,
) -> tuple[DeploymentCommand, DeploymentOperation]:
    row = conn.execute(
        "SELECT command_json,status_json FROM product_ops_deployments WHERE org_id=? AND operation_id=?",
        (str(org_id), str(identifier)),
    ).fetchone()
    if row is None:
        raise missing()
    command = DeploymentCommand.model_validate_json(row[0])
    status = DeploymentOperation.model_validate_json(row[1])
    if (command.org_id, command.deployment_operation_id) != (org_id, identifier):
        raise missing()
    if (command.deployment_operation_id, command.release_id, command.action, command.target_ratio) != (
        status.deployment_operation_id,
        status.release_id,
        status.action,
        status.target_ratio,
    ):
        raise missing()
    return command, status


def update_operation(conn: sqlite3.Connection, org_id: UUID, item: DeploymentOperation) -> None:
    conn.execute(
        "UPDATE product_ops_deployments SET status_json=? WHERE org_id=? AND operation_id=?",
        (item.model_dump_json(), str(org_id), str(item.deployment_operation_id)),
    )


def list_releases(
    conn: sqlite3.Connection,
    org_id: UUID,
    cursor: UUID | None,
    environment: str | None,
    status: str | None,
    limit: int,
) -> tuple[Release, ...]:
    before: tuple[datetime, UUID] | None = None
    if cursor is not None:
        value = read(conn, org_id, cursor)
        before = value.updated_at, value.release_id
    rows = conn.execute(
        "SELECT current_json FROM product_ops_releases WHERE org_id=? "
        "AND (? IS NULL OR environment=?) AND (? IS NULL OR json_extract(current_json,'$.state')=?) "
        "AND (? IS NULL OR (updated_at,release_id)<(?,?)) ORDER BY updated_at DESC,release_id DESC LIMIT ?",
        (
            str(org_id),
            environment,
            environment,
            status,
            status,
            before[0].timestamp() if before else None,
            before[0].timestamp() if before else None,
            str(before[1]) if before else None,
            limit,
        ),
    )
    return tuple(Release.model_validate_json(row[0]) for row in rows)
