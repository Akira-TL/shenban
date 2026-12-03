import sqlite3
from datetime import UTC, date, datetime
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.grants.access import GrantPermit
from shenban.product.identity.store import secret_digest
from shenban.product.notifications.plan_derived_events import stage_plan_derived
from shenban.product.plans.models import PlanVersion, PublicationReceipt, PublishPlan

PUBLICATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS product_plan_publications (
    plan_version_id TEXT PRIMARY KEY REFERENCES product_plan_versions(plan_version_id) ON DELETE CASCADE,
    draft_version_id TEXT NOT NULL UNIQUE REFERENCES product_plan_versions(plan_version_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    version INTEGER NOT NULL CHECK(version>=1),
    effective_on TEXT NOT NULL,
    effective_at REAL NOT NULL,
    superseded_on TEXT,
    delivery_id TEXT NOT NULL UNIQUE,
    scheduled_count INTEGER NOT NULL CHECK(scheduled_count>=0),
    UNIQUE(child_id,version)
);
CREATE INDEX IF NOT EXISTS product_plan_publications_effective
ON product_plan_publications(child_id,effective_on,superseded_on);
CREATE TABLE IF NOT EXISTS product_plan_publish_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    org_id TEXT,
    identity_provider TEXT NOT NULL,
    identity_subject TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    plan_version_id TEXT NOT NULL REFERENCES product_plan_publications(plan_version_id) ON DELETE CASCADE,
    PRIMARY KEY(actor_id, operation_id)
);
CREATE INDEX IF NOT EXISTS product_plan_publish_operations_version
ON product_plan_publish_operations(plan_version_id);
CREATE TABLE IF NOT EXISTS product_plan_publication_approvals (
    plan_version_id TEXT PRIMARY KEY REFERENCES product_plan_publications(plan_version_id) ON DELETE CASCADE,
    approval_ref TEXT NOT NULL,
    policy_revision INTEGER NOT NULL CHECK(policy_revision>=1)
);
CREATE TRIGGER IF NOT EXISTS product_plan_published_no_snapshot_update
BEFORE UPDATE OF plan_id,child_id,version,revision,snapshot_json ON product_plan_versions
WHEN OLD.version>0
BEGIN
    SELECT RAISE(ABORT,'published plan snapshot is immutable');
END;
"""


def binding(plan_id: UUID, permit: GrantPermit, body: PublishPlan) -> tuple[str, str | None, str, str, str]:
    return (
        str(plan_id),
        permit.org_id,
        permit.identity_provider,
        permit.identity_subject,
        secret_digest(body.model_dump_json(by_alias=True)),
    )


def next_version(connection: sqlite3.Connection, child_id: UUID) -> int:
    row = connection.execute(
        "SELECT COALESCE(MAX(version),0)+1 FROM product_plan_versions WHERE child_id=?", (str(child_id),)
    ).fetchone()
    return int(row[0])


def record_publication_approval(
    connection: sqlite3.Connection, version_id: UUID, approval_ref: UUID, policy_revision: int
) -> None:
    connection.execute(
        "INSERT INTO product_plan_publication_approvals (plan_version_id,approval_ref,policy_revision) VALUES (?,?,?)",
        (str(version_id), str(approval_ref), policy_revision),
    )


def operation_receipt(
    connection: sqlite3.Connection, plan_id: UUID, permit: GrantPermit, key: UUID, body: PublishPlan
) -> PublicationReceipt | None:
    row = connection.execute(
        "SELECT o.plan_id,o.org_id,o.identity_provider,o.identity_subject,o.request_digest,"
        "p.plan_version_id,p.child_id,p.version,p.delivery_id,p.effective_at,p.scheduled_count "
        "FROM product_plan_publish_operations o JOIN product_plan_publications p USING(plan_version_id) "
        "WHERE o.actor_id=? AND o.operation_id=?",
        (permit.actor_id, str(key)),
    ).fetchone()
    if row is None:
        return None
    if tuple(row)[:5] != binding(plan_id, permit, body) or row["child_id"] != permit.child_id:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原发布标识已用于不同的计划或预览")
    return PublicationReceipt(
        plan_version_id=row["plan_version_id"],
        version=row["version"],
        delivery_id=row["delivery_id"],
        effective_at=datetime.fromtimestamp(row["effective_at"], UTC),
        scheduled_count=row["scheduled_count"],
    )


def insert_publication(
    connection: sqlite3.Connection,
    *,
    draft: PlanVersion,
    result: PublicationReceipt,
    effective_on: date,
    permit: GrantPermit,
    key: UUID,
    body: PublishPlan,
) -> None:
    child = str(draft.child_id)
    day = effective_on.isoformat()
    connection.execute(
        "UPDATE product_plan_publications SET superseded_on=? WHERE child_id=? "
        "AND (superseded_on IS NULL OR superseded_on>?)",
        (day, child, day),
    )
    connection.execute(
        "INSERT INTO product_plan_publications (plan_version_id,draft_version_id,child_id,version,effective_on,"
        "effective_at,delivery_id,scheduled_count) VALUES (?,?,?,?,?,?,?,?)",
        (
            str(result.plan_version_id),
            str(draft.plan_version_id),
            child,
            result.version,
            day,
            result.effective_at.timestamp(),
            str(result.delivery_id),
            result.scheduled_count,
        ),
    )
    connection.execute(
        "INSERT INTO product_plan_publish_operations (actor_id,operation_id,plan_id,org_id,identity_provider,"
        "identity_subject,request_digest,plan_version_id) VALUES (?,?,?,?,?,?,?,?)",
        (permit.actor_id, str(key), *binding(draft.plan_id, permit, body), str(result.plan_version_id)),
    )
    if draft.derived_from is not None:
        stage_plan_derived(connection, draft.child_id, result.plan_version_id)
