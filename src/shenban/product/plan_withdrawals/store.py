import sqlite3
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.grants.access import GrantPermit
from shenban.product.plan_withdrawals.models import WithdrawalResult

PUBLICATION_MATCH = (
    " LEFT JOIN product_plan_publications p ON p.plan_version_id=v.plan_version_id "
    "AND p.child_id=v.child_id AND p.version=v.version"
)
WITHDRAWALS = (
    "SELECT w.*,v.child_id,v.revision AS version_revision,v.status AS version_status,v.version,"
    "p.effective_on AS published_on FROM product_plan_withdrawals w JOIN product_plan_versions v USING(plan_version_id)"
    + PUBLICATION_MATCH
)


def target_version(conn: sqlite3.Connection, plan_version_id: UUID) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT v.*,p.effective_on,p.superseded_on FROM product_plan_versions v"
        + PUBLICATION_MATCH
        + " WHERE v.plan_version_id=?",
        (str(plan_version_id),),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的训练计划版本")
    return row


def withdrawal(conn: sqlite3.Connection, withdrawal_id: UUID) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(WITHDRAWALS + " WHERE w.withdrawal_id=?", (str(withdrawal_id),)).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的计划撤回回执")
    return row


def pending(conn: sqlite3.Connection, now: datetime) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        WITHDRAWALS + " WHERE w.status='queued' AND w.effective_at<=? ORDER BY w.effective_at,w.sequence LIMIT 1",
        (now.timestamp(),),
    ).fetchone()
    return row


def result(row: sqlite3.Row) -> WithdrawalResult:
    return WithdrawalResult(
        withdrawal_id=row["withdrawal_id"],
        plan_version_id=row["plan_version_id"],
        child_id=row["child_id"],
        status=row["status"],
        effective_at=datetime.fromtimestamp(row["effective_at"], UTC),
        reason=row["reason"],
        withdrawn_count=row["withdrawn_count"],
        failure_code=row["failure_code"],
    )


def audit(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    permit: GrantPermit,
    now: datetime,
    action: str,
    outcome: str,
) -> None:
    diff = AuditDiff(fields=("status", "effectiveAt", "withdrawalId"), revision=row["expected_revision"])
    conn.execute(
        "INSERT INTO product_audit_events "
        "(audit_id,actor_id,org_id,child_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) "
        "VALUES (?,?,?,?,'plan',?,?,?,'service',?,?,?)",
        (
            str(uuid4()),
            permit.actor_id,
            permit.org_id,
            row["child_id"],
            row["plan_version_id"],
            action,
            diff.model_dump_json(by_alias=True),
            row["request_id"],
            now.timestamp(),
            outcome,
        ),
    )
