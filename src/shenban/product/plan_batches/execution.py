import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from sqlite3 import Connection, Row
from threading import Event
from uuid import UUID, uuid5

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, IdentityView
from shenban.product.identity.store import IdentityStore, expired
from shenban.product.plan_batches import store, withdrawal_scope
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
POLL_SECONDS = 0.5
LEASE_SECONDS = 30
MAX_FAILURES = 5


@dataclass(frozen=True)
class DispatchSession(ActiveSession):
    claim: store.DispatchClaim
    token: str = field(default="", init=False, repr=False)


class DispatchIdentities(IdentityStore):
    def session(self, conn: Connection, claim: store.DispatchClaim, now: datetime) -> DispatchSession:
        deadline = store.dispatch_session_deadline(conn, claim, now.timestamp())
        if deadline is None:
            raise expired()
        return DispatchSession(
            session_id=claim.session_id,
            expires_at=datetime.fromtimestamp(deadline, UTC),
            identity=self.identity(conn, claim.actor_id, now=now),
            claim=claim,
        )

    def current_identity(self, connection: Connection, session: ActiveSession, now: datetime) -> IdentityView:
        if not isinstance(session, DispatchSession):
            return super().current_identity(connection, session, now)
        claim = session.claim
        if session.session_id != claim.session_id or session.identity.user_id != claim.actor_id:
            raise expired()
        identity = self.session(connection, claim, now).identity
        if (identity.identity_provider, identity.identity_subject) != (
            session.identity.identity_provider,
            session.identity.identity_subject,
        ):
            raise expired()
        return identity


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
        session: ActiveSession,
        identities: IdentityStore,
    ) -> None:
        self.plans = plans
        self.settings, self.clock, self.catalog = plans.settings, plans.clock, plans.catalog
        self.permissions = WithdrawalPermissions(access)
        self.permissions.grants.identities = identities
        self.permissions.group_id = group_id
        self.accepted, self.child_id, self.session = accepted, child_id, session
        self.operation_key = uuid5(accepted.batch_operation_id, child_id)

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[Connection]:
        with self.plans.transaction(write=write) as conn:
            op = self.accepted.batch_operation_id
            if pending(conn, op, self.child_id) is None:
                raise store.invalid_state("此批次撤回申请已有处理结果")
            yield conn
            self.permissions.grants.identities.current_identity(conn, self.session, self.clock())
            receipt = conn.execute(
                "SELECT withdrawal_id FROM product_plan_withdrawals WHERE actor_id=? AND operation_id=?",
                (self.session.identity.user_id, str(self.operation_key)),
            ).fetchone()
            if receipt is None:
                raise ValueError("未找到撤回申请的持久回执")
            recorded = store.save_outcome(
                conn,
                self.accepted.batch_id,
                op,
                self.child_id,
                "withdrawal_requested",
                withdrawal_id=receipt["withdrawal_id"],
            )
            if not recorded:
                raise store.invalid_state("此批次撤回申请已有处理结果")
            withdrawal_scope.remember(conn, self.accepted, self.child_id, receipt["withdrawal_id"])


class Execution:
    def __init__(self, access: ProductAccess, plans: Plans) -> None:
        self.access = access
        self.plans = plans
        self.identities = DispatchIdentities(access.settings)
        self.permissions = BatchPermissions(access)
        self.permissions.grants.identities = self.identities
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
            if str(target.child_id) != child:
                raise store.invalid_state("分发预览与本次的儿童不一致")
            allowed = self.permissions.target(conn, session, org, group, target.child_id, write=True)
            if target.schedule is None:
                raise ProductError(409, target.error_code or "PLAN_PREVIEW_CHANGED", "请重新核对失败项的发布预览")
            draft = batch_draft(template, target.child_id, target.item_id, allowed)
            effective = datetime.fromisoformat(operation["effective_at"])
            recheck(conn, target, allowed, effective)
            now = self.plans.clock()
            preview = calculate(self.publications, conn, session, draft, allowed, effective, now)
            if target.schedule != schedule(preview) or target.publication_policy_binding != preview.policy_binding:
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
            self.identities.current_identity(conn, session, self.plans.clock())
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
            if str(target.child_id) != child or str(store.template(conn, receipt.plan_version_id).child_id) != child:
                raise store.invalid_state("撤回版本与本次的儿童不一致")

        group = UUID(batch["group_id"]) if batch["group_id"] else None
        scoped_plans = WithdrawalPlans(self.access, self.plans, accepted, group, child, session, self.identities)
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

    def run_pending(self, session: DispatchSession, stop: Event) -> None:
        org, accepted = session.claim.org_id, session.claim.receipt
        actor, op_id = session.identity.user_id, accepted.batch_operation_id
        with self.plans.transaction() as conn:
            self.permissions.membership(conn, session, org, write=True)
            batch = store.batch(conn, accepted.batch_id, actor, org)
            operation = store.operation(conn, op_id, accepted.batch_id, actor)
            children = tuple(
                row[0]
                for row in conn.execute(
                    "SELECT child_id FROM product_plan_batch_attempts "
                    "WHERE operation_id=? AND state='pending' ORDER BY child_id",
                    (str(op_id),),
                )
            )
        execute = self.withdraw if operation["kind"] == "withdraw" else self.publish
        retry = None
        for child in children:
            if stop.is_set():
                break
            try:
                execute(session, accepted, batch, operation, child)
            except ProductError as error:
                if error.retryable:
                    retry = error
                    continue
                with self.plans.transaction(write=True) as conn:
                    self.permissions.membership(conn, session, org, write=True)
                    store.save_failure(conn, accepted, child, error.code, self.plans.clock())
        if retry is not None:
            raise retry

    def dispatch(self, claim: store.DispatchClaim, stop: Event) -> None:
        delay: int | None = 0
        failures = claim.failures
        retryable = False
        try:
            if not stop.is_set():
                with self.plans.transaction() as conn:
                    session = self.identities.session(conn, claim, self.plans.clock())
                self.run_pending(session, stop)
        except ProductError as error:
            LOG.warning("计划批次自动执行受阻，错误代码 %s", error.code)
            retryable = error.retryable
            delay = None
        except Exception as error:
            LOG.error("计划批次自动执行异常（%s）", type(error).__name__)
            retryable = True

        if retryable:
            failures += 1
            delay = 2**failures if failures < MAX_FAILURES else None
        with self.plans.transaction(write=True) as conn:
            next_attempt = self.plans.clock().timestamp() + delay if delay is not None else None
            store.finish_dispatch(conn, claim, next_attempt, failures)

    def process_next(self, stop: Event) -> bool:
        with self.plans.transaction() as conn:
            if store.due_dispatch(conn, self.plans.clock().timestamp()) is None:
                return False
        if stop.is_set():
            return False
        with self.plans.transaction(write=True) as conn:
            claim = store.claim_dispatch(conn, self.plans.clock().timestamp(), LEASE_SECONDS)
        if claim is None:
            return False
        self.dispatch(claim, stop)
        return True

    def maintain(self, stop: Event) -> None:
        unavailable = False
        while not stop.is_set():
            try:
                progressed = self.process_next(stop)
                unavailable = False
                if progressed:
                    continue
            except ProductError as error:
                if not unavailable:
                    LOG.warning("计划批次执行队列暂不可用，错误代码 %s", error.code)
                unavailable = True
            stop.wait(5 if unavailable else POLL_SECONDS)
