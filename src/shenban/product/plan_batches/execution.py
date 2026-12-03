import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from sqlite3 import Connection, Row
from uuid import UUID, uuid5

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.plan_batches import store
from shenban.product.plan_batches.authority import BatchPermissions, WithdrawalPermissions
from shenban.product.plan_batches.models import Accepted, FrozenTarget
from shenban.product.plan_batches.publication import batch_draft, calculate, recheck, schedule
from shenban.product.plan_withdrawals.models import WithdrawPlan
from shenban.product.plan_withdrawals.service import Withdrawals
from shenban.product.plans.models import PlanVersion, PublicationReceipt, PublishPlan
from shenban.product.plans.publication import Publications
from shenban.product.plans.service import Plans
from shenban.product.plans.store import insert_draft

LOG = logging.getLogger(__name__)


def pending(conn: Connection, operation_id: UUID, child: str) -> Row | None:
    return conn.execute(
        "SELECT * FROM product_plan_batch_attempts WHERE operation_id=? AND child_id=? AND state='pending'",
        (str(operation_id), child),
    ).fetchone()


class WithdrawalPlans(Plans):
    def __init__(
        self,
        access: ProductAccess,
        plans: Plans,
        accepted: Accepted,
        group_id: UUID | None,
        child_id: str,
        actor: str,
    ) -> None:
        self.plans = plans
        self.settings, self.clock, self.catalog = plans.settings, plans.clock, plans.catalog
        self.permissions = WithdrawalPermissions(access)
        self.permissions.group_id = group_id
        self.accepted, self.child_id, self.actor = accepted, child_id, actor
        self.operation_key = uuid5(accepted.batch_operation_id, child_id)

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[Connection]:
        with self.plans.transaction(write=write) as conn:
            op = self.accepted.batch_operation_id
            if pending(conn, op, self.child_id) is None:
                raise store.invalid_state("此批次撤回申请已有处理结果")
            yield conn
            receipt = conn.execute(
                "SELECT withdrawal_id FROM product_plan_withdrawals WHERE actor_id=? AND operation_id=?",
                (self.actor, str(self.operation_key)),
            ).fetchone()
            if receipt is None:
                raise ValueError("未找到撤回申请的持久回执")
            store.save_outcome(
                conn,
                self.accepted.batch_id,
                op,
                self.child_id,
                "withdrawal_requested",
                withdrawal_id=receipt["withdrawal_id"],
            )


class Execution:
    def __init__(self, access: ProductAccess, plans: Plans, permissions: BatchPermissions) -> None:
        self.access = access
        self.plans = plans
        self.permissions = permissions
        self.publications = Publications(plans)

    def publish(
        self,
        session: ActiveSession,
        accepted: Accepted,
        batch: Row,
        operation: Row,
        child: str,
    ) -> None:
        op_id = accepted.batch_operation_id
        with self.plans.transaction(write=True) as conn:
            item = pending(conn, op_id, child)
            if item is None:
                return
            template = PlanVersion.model_validate_json(batch["template_json"])
            org = batch["org_id"]
            group = UUID(batch["group_id"]) if batch["group_id"] else None
            self.permissions.target(conn, session, org, group, template.child_id)
            target = FrozenTarget.model_validate_json(item["frozen_json"])
            allowed = self.permissions.target(conn, session, org, group, target.child_id, write=True)
            if target.schedule is None:
                raise ProductError(409, target.error_code or "PLAN_PREVIEW_CHANGED", "请重新核对失败项的发布预览")
            draft = batch_draft(template, target.child_id, target.item_id, allowed)
            effective = datetime.fromisoformat(operation["effective_at"])
            recheck(conn, target, allowed, effective)
            now = self.plans.clock()
            preview = calculate(self.publications, conn, session, draft, allowed, effective, now)
            if target.schedule != schedule(preview):
                raise store.changed()
            self.permissions.recheck(conn, session, allowed)
            body = PublishPlan(
                expected_revision=draft.revision, effective_at=preview.effective_at, preview_hash=preview.preview_hash
            )
            source = draft.model_copy(update={"status": "superseded"})
            insert_draft(conn, source, source.model_dump_json(by_alias=True), now.timestamp())
            result = self.publications.commit(
                conn, draft, allowed, body, uuid5(op_id, child), operation["request_id"], preview, now
            )
            store.save_outcome(conn, accepted.batch_id, op_id, child, "published", publication=result.model_dump_json())

    def withdraw(
        self,
        session: ActiveSession,
        accepted: Accepted,
        batch: Row,
        operation: Row,
        child: str,
    ) -> None:
        op_id = accepted.batch_operation_id
        with self.plans.transaction() as conn:
            item = pending(conn, op_id, child)
            if item is None:
                return
            target = FrozenTarget.model_validate_json(item["frozen_json"])
            published = store.last_publication(conn, batch["batch_id"], child)
            if published is None or published["publication_json"] is None:
                raise store.invalid_state("该儿童没有此批次可撤回的发布版本")
            receipt = PublicationReceipt.model_validate_json(published["publication_json"])

        group = UUID(batch["group_id"]) if batch["group_id"] else None
        scoped_plans = WithdrawalPlans(self.access, self.plans, accepted, group, child, session.identity.user_id)
        command = WithdrawPlan(
            effective_at=datetime.fromisoformat(operation["effective_at"]),
            reason=operation["reason"],
            expected_revision=target.expected_revision,
        )
        Withdrawals(scoped_plans).request(
            session,
            receipt.plan_version_id,
            batch["org_id"],
            command,
            scoped_plans.operation_key,
            operation["request_id"],
        )

    def run(self, session: ActiveSession, org: str, accepted: Accepted) -> None:
        try:
            with self.plans.transaction() as conn:
                batch = store.batch(conn, accepted.batch_id, session.identity.user_id, org)
                op_id = accepted.batch_operation_id
                operation = store.operation(conn, op_id, accepted.batch_id)
                children = tuple(
                    row[0]
                    for row in conn.execute(
                        "SELECT child_id FROM product_plan_batch_attempts "
                        "WHERE operation_id=? AND state='pending' ORDER BY child_id",
                        (str(op_id),),
                    )
                )
            execute = self.withdraw if operation["kind"] == "withdraw" else self.publish
            for child in children:
                try:
                    execute(session, accepted, batch, operation, child)
                except ProductError as error:
                    with self.plans.transaction(write=True) as conn:
                        store.save_outcome(conn, accepted.batch_id, op_id, child, "failed", error=error.code)
        except ProductError as error:
            LOG.warning("计划批次待恢复，错误代码 %s", error.code)
