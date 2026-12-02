import hashlib
import sqlite3
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.grants.access import GrantPermit
from shenban.product.plans.models import DraftInput, PlanVersion


@dataclass(frozen=True)
class DraftOperation:
    permit: GrantPermit
    action: Literal["create", "replace"]
    key: UUID
    target_id: UUID
    request_id: str
    body: DraftInput

    @property
    def binding(self) -> tuple[str, str | None, str, str, str]:
        return (
            str(self.target_id),
            self.permit.org_id,
            self.permit.identity_provider,
            self.permit.identity_subject,
            hashlib.sha256(self.body.model_dump_json(by_alias=True).encode()).hexdigest(),
        )


def receipt(conn: sqlite3.Connection, operation: DraftOperation) -> PlanVersion | None:
    row = conn.execute(
        "SELECT o.target_id,o.org_id,o.identity_provider,o.identity_subject,o.request_digest,"
        "o.plan_version_id,o.revision,h.snapshot_json "
        "FROM product_plan_draft_operations o JOIN product_plan_draft_history h USING(plan_version_id,revision) "
        "WHERE o.actor_id=? AND o.action=? AND o.idempotency_key=?",
        (operation.permit.actor_id, operation.action, str(operation.key)),
    ).fetchone()
    if row is None:
        return None
    if tuple(row)[:5] != operation.binding:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的计划内容或范围")
    plan = PlanVersion.model_validate_json(row["snapshot_json"])
    if (
        str(plan.child_id) != operation.permit.child_id
        or str(plan.author_id) != operation.permit.actor_id
        or str(plan.plan_version_id) != row["plan_version_id"]
        or plan.revision != row["revision"]
        or (operation.action == "replace" and plan.plan_id != operation.target_id)
    ):
        raise ValueError("计划回执与存储标识不一致")
    return plan


def stored_version(row: sqlite3.Row) -> PlanVersion:
    value = PlanVersion.model_validate_json(row["snapshot_json"])
    identifiers = (str(value.plan_id), str(value.plan_version_id), str(value.child_id))
    versions = (value.version, value.revision, value.status)
    if (*identifiers, *versions) != tuple(
        row[name] for name in ("plan_id", "plan_version_id", "child_id", "version", "revision", "status")
    ):
        raise ValueError("计划版本与存储标识不一致")
    return value


def plan_for_update(conn: sqlite3.Connection, plan_id: UUID) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM product_plan_versions WHERE plan_id=? "
        "ORDER BY (status='draft') DESC,version DESC,created_at DESC,plan_version_id DESC LIMIT 1",
        (str(plan_id),),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的训练计划")
    return row


def derived_version(conn: sqlite3.Connection, child_id: UUID, version_id: UUID) -> PlanVersion:
    row = conn.execute(
        "SELECT * FROM product_plan_versions WHERE child_id=? AND plan_version_id=? AND version>0 AND status<>'draft'",
        (str(child_id), str(version_id)),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有该儿童可引用的已发布计划版本")
    return stored_version(row)


def insert_draft(conn: sqlite3.Connection, result: PlanVersion, snapshot: str, now: float) -> None:
    conn.execute(
        "INSERT INTO product_plan_versions "
        "(plan_version_id,plan_id,child_id,version,revision,status,snapshot_json,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            str(result.plan_version_id),
            str(result.plan_id),
            str(result.child_id),
            result.version,
            result.revision,
            result.status,
            snapshot,
            now,
            now,
        ),
    )


def revision_conflict(revision: int) -> ProductError:
    return ProductError(409, "REVISION_CONFLICT", "计划草稿已更新，请保留本地修改并重新核对", current_revision=revision)


def replace_draft(
    conn: sqlite3.Connection, current: PlanVersion, result: PlanVersion, snapshot: str, now: float
) -> None:
    changed = conn.execute(
        "UPDATE product_plan_versions SET revision=?,snapshot_json=?,updated_at=? "
        "WHERE plan_version_id=? AND status='draft' AND revision=?",
        (result.revision, snapshot, now, str(current.plan_version_id), current.revision),
    )
    if changed.rowcount != 1:
        raise revision_conflict(plan_for_update(conn, current.plan_id)["revision"])


def save_receipt(
    conn: sqlite3.Connection,
    operation: DraftOperation,
    result: PlanVersion,
    snapshot: str,
    fields: tuple[str, ...],
    now: float,
) -> None:
    permit = operation.permit
    version_id = str(result.plan_version_id)
    permission = (permit.actor_id, permit.org_id, permit.grant_id, permit.grant_version)
    conn.execute(
        "INSERT INTO product_plan_draft_history "
        "(plan_version_id,revision,actor_id,org_id,grant_id,grant_version,snapshot_json,occurred_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (version_id, result.revision, *permission, snapshot, now),
    )
    conn.execute(
        "INSERT INTO product_plan_draft_operations "
        "(actor_id,action,idempotency_key,target_id,org_id,identity_provider,identity_subject,request_digest,"
        "plan_version_id,revision) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (permit.actor_id, operation.action, str(operation.key), *operation.binding, version_id, result.revision),
    )
    conn.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) VALUES (?,?,?,?,'plan',?,?,?,'service',?,?,'success')",
        (
            str(uuid4()),
            permit.actor_id,
            permit.org_id,
            str(result.child_id),
            str(result.plan_id),
            "plan.draft.created" if operation.action == "create" else "plan.draft.updated",
            AuditDiff(fields=fields, revision=result.revision).model_dump_json(by_alias=True),
            operation.request_id,
            now,
        ),
    )


def erase_child_plans(connection: sqlite3.Connection, child_id: str | UUID) -> None:
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM main.sqlite_schema WHERE type='table' AND name IN "
            "('product_plan_draft_operations','product_plan_draft_history','product_plan_versions')"
        )
    }
    parameters = (str(child_id),)
    for table in ("product_plan_draft_operations", "product_plan_draft_history"):
        if table in tables:
            connection.execute(
                f"DELETE FROM main.{table} WHERE plan_version_id IN "
                "(SELECT plan_version_id FROM main.product_plan_versions WHERE child_id=?)",
                parameters,
            )
    if "product_plan_versions" in tables:
        connection.execute("DELETE FROM main.product_plan_versions WHERE child_id=?", parameters)
