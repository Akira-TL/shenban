import logging
import sqlite3
from datetime import datetime
from threading import Event
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantPermit
from shenban.product.notifications.withdrawal_events import stage_withdrawal_event
from shenban.product.plan_batches import withdrawal_scope
from shenban.product.plan_withdrawals.store import audit, pending
from shenban.product.plans.service import Plans
from shenban.product.recovery.ledger import RecoveryError

LOG = logging.getLogger(__name__)


def cancel_scheduled(
    conn: sqlite3.Connection,
    plans: Plans,
    row: sqlite3.Row,
    permit: GrantPermit,
    now: datetime,
) -> int:
    if (
        permit.actor_id != row["actor_id"]
        or permit.child_id != row["child_id"]
        or permit.scope != "plan.write"
        or permit.purpose != "service"
    ):
        raise plans.permissions.grants.denied()
    resource = ChildResource(row["child_id"], row["child_id"], permit.data_origin, True)
    plans.permissions.grants.require_task(conn, permit, resource)
    withdrawal_scope.require_current(conn, row, permit, now)
    if (
        row["published_on"] is None
        or row["version"] < 1
        or row["version_revision"] != row["expected_revision"]
        or row["version_status"] not in ("published", "active")
    ):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "原训练计划版本已变化")
    changed = conn.execute(
        "UPDATE product_training_task_instances SET status='withdrawn',revision=revision+1,updated_at=? "
        "WHERE plan_version_id=? AND child_id=? AND status='scheduled' AND scheduled_date>=?",
        (now.timestamp(), row["plan_version_id"], row["child_id"], row["effective_on"]),
    )
    return changed.rowcount


def execute(conn: sqlite3.Connection, plans: Plans, row: sqlite3.Row, now: datetime) -> None:
    permit = GrantPermit.model_validate_json(row["permit_json"])
    status, audit_result = "succeeded", "success"
    count: int | None = None
    failure = None
    conn.execute("SAVEPOINT withdraw_tasks")
    try:
        count = cancel_scheduled(conn, plans, row, permit, now)
    except (ProductError, sqlite3.IntegrityError) as error:
        conn.execute("ROLLBACK TO withdraw_tasks")
        status, audit_result = "failed", "failure"
        failure = (
            "AUTHORITY_CHANGED"
            if isinstance(error, ProductError) and error.status in (401, 403, 404)
            else "WITHDRAWAL_FAILED"
        )
    conn.execute("RELEASE withdraw_tasks")
    conn.execute(
        "UPDATE product_plan_withdrawals SET status=?,finished_at=?,withdrawn_count=?,failure_code=? "
        "WHERE withdrawal_id=? AND status='queued'",
        (status, now.timestamp(), count, failure, row["withdrawal_id"]),
    )
    audit(conn, row, permit, now, "plan.withdrawal.finished", audit_result)
    if status == "succeeded":
        stage_withdrawal_event(conn, UUID(row["withdrawal_id"]), now)


def process_next(plans: Plans) -> bool:
    with plans.transaction() as conn:
        if pending(conn, plans.clock()) is None:
            return False
    with plans.transaction(write=True) as conn:
        now = plans.clock()
        row = pending(conn, now)
        if row is None:
            return False
        execute(conn, plans, row, now)
    return True


def maintain(plans: Plans, stop: Event) -> None:
    unavailable = False
    while not stop.is_set():
        try:
            progressed = process_next(plans)
            unavailable = False
            if progressed:
                continue
        except (ProductError, RecoveryError) as error:
            if not unavailable:
                LOG.warning("计划撤回存储暂不可用（%s）", type(error).__name__)
                unavailable = True
        stop.wait(0.5)
