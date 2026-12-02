from datetime import date
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from shenban.product.errors import FieldError, ProductError
from shenban.product.grants.access import GrantPermit
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.plan_withdrawals.models import WithdrawalAccepted, WithdrawalResult, WithdrawPlan
from shenban.product.plan_withdrawals.store import audit, result, target_version, withdrawal
from shenban.product.plans.publication import require_release
from shenban.product.plans.service import Plans


def require_current_version(status: str, version: int, closes: str | None, starts: str | None, today: date) -> None:
    if version < 1 or status not in ("published", "active"):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "只能撤回已发布且仍有效的计划版本")
    if closes is not None and (closes <= today.isoformat() or (starts is not None and closes <= starts)):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "该计划版本已被替换")


class Withdrawals:
    def __init__(self, plans: Plans) -> None:
        self.plans = plans

    def request(
        self,
        session: ActiveSession,
        plan_version_id: UUID,
        org_id: str | None,
        command: WithdrawPlan,
        key: UUID,
        request_id: str,
    ) -> WithdrawalAccepted:
        with self.plans.transaction(write=True) as conn:
            target = target_version(conn, plan_version_id)
            child_id = UUID(target["child_id"])
            access = self.plans.permissions.authorize(conn, session, child_id, org_id)
            permit = access.permit
            if permit.scope != "plan.write":
                raise self.plans.permissions.grants.denied()
            digest = secret_digest(f"{plan_version_id}\n{command.model_dump_json(by_alias=True)}")
            previous = conn.execute(
                "SELECT withdrawal_id,request_digest,permit_json FROM product_plan_withdrawals "
                "WHERE actor_id=? AND operation_id=?",
                (permit.actor_id, str(key)),
            ).fetchone()
            if previous is not None:
                original = GrantPermit.model_validate_json(previous["permit_json"])
                if (
                    previous["request_digest"],
                    original.identity_provider,
                    original.identity_subject,
                    original.org_id,
                ) != (
                    digest,
                    permit.identity_provider,
                    permit.identity_subject,
                    permit.org_id,
                ):
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原撤回编号已用于其他请求或机构")
                return WithdrawalAccepted(withdrawal_id=previous["withdrawal_id"])
            require_release(access.child)
            now = self.plans.clock()
            zone = ZoneInfo(access.timezone)
            today = now.astimezone(zone).date()
            require_current_version(
                target["status"], target["version"], target["superseded_on"], target["effective_on"], today
            )
            if target["revision"] != command.expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "计划版本条件已变化，请重新读取", current_revision=target["revision"]
                )
            effective_on = command.effective_at.astimezone(zone).date()
            if effective_on < today:
                field = FieldError(field="effectiveAt", code="INVALID_FIELD", message="请选择家庭当地今天或未来时间")
                raise ProductError(422, "VALIDATION_FAILED", "撤回生效日早于家庭当地今天", (field,))
            if conn.execute(
                "SELECT 1 FROM product_plan_withdrawals WHERE plan_version_id=? AND status IN ('queued','succeeded')",
                (str(plan_version_id),),
            ).fetchone():
                raise ProductError(409, "STATE_TRANSITION_INVALID", "该版本正在撤回或已经撤回")
            self.plans.permissions.recheck(conn, session, access)
            withdrawal_id = uuid4()
            conn.execute(
                "INSERT INTO product_plan_withdrawals "
                "(withdrawal_id,plan_version_id,actor_id,operation_id,request_id,request_digest,"
                "permit_json,expected_revision,effective_at,effective_on,reason,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(withdrawal_id),
                    str(plan_version_id),
                    permit.actor_id,
                    str(key),
                    request_id,
                    digest,
                    permit.model_dump_json(by_alias=True),
                    command.expected_revision,
                    command.effective_at.timestamp(),
                    effective_on.isoformat(),
                    command.reason,
                    now.timestamp(),
                ),
            )
            audit(conn, withdrawal(conn, withdrawal_id), permit, now, "plan.withdrawal.requested", "success")
            return WithdrawalAccepted(withdrawal_id=withdrawal_id)

    def read(self, session: ActiveSession, withdrawal_id: UUID, org_id: str | None) -> WithdrawalResult:
        with self.plans.transaction() as conn:
            row = withdrawal(conn, withdrawal_id)
            self.plans.permissions.authorize(conn, session, UUID(row["child_id"]), org_id)
            return result(row)
