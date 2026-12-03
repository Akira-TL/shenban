import sqlite3
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import ChildActivity
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.errors import FieldError, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.overview.access import OverviewAccess
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.rewards.service import Rewards
from shenban.product.rewards.settlement import SettlementPolicies, training_availability, training_reward
from shenban.product.rewards.store import record_training_source
from shenban.product.training_completion.evidence import verify_items
from shenban.product.training_completion.models import (
    CompleteTraining,
    CompletionReceipt,
    StaffTrainingHistory,
    TrainingFootprints,
    TrainingSummary,
)
from shenban.product.training_completion.store import (
    activity,
    consecutive_days,
    current_receipt,
    operation_receipt,
    remember_operation,
    training_history,
)
from shenban.product.training_practice.access import approved_material, require_practice_child
from shenban.product.training_practice.intervals import merge_intervals, validate_intervals
from shenban.product.training_practice.models import StartSession
from shenban.product.training_practice.sessions import assigned_task
from shenban.product.training_practice.store import INTERVALS, stored_session, transaction, view


def require_ended_at(ended_at: datetime, started_at: datetime, now: datetime) -> None:
    if not started_at <= ended_at <= now:
        message = "结束时间须位于会话开始与当前服务时间之间"
        error = FieldError(field="endedAt", code="INVALID_FIELD", message=message)
        raise ProductError(422, "VALIDATION_FAILED", message, (error,))


def save_completion(
    conn: sqlite3.Connection, receipt: CompletionReceipt, revision: int, intervals_json: bytes, now: datetime
) -> None:
    event_id = str(receipt.completion_event_id)
    training_id = str(receipt.training_session_id)
    task_id = str(receipt.task_instance_id) if receipt.task_instance_id is not None else None
    child_id = str(receipt.child_id)
    ended_at = receipt.ended_at.timestamp()
    changed = conn.execute(
        "UPDATE product_training_sessions SET status='completed',ended_at=?,active_intervals=?,"
        "effective_duration_ms=?,revision=revision+1 WHERE training_session_id=? AND status='active' AND revision=?",
        (ended_at, intervals_json, receipt.summary.effective_duration_ms, training_id, revision),
    )
    if changed.rowcount != 1:
        raise ProductError(409, "REVISION_CONFLICT", "训练会话已经变化，请重新读取")
    event_type, resource_id, resource_version = "training.completed", training_id, revision + 1
    if task_id is not None:
        task = conn.execute(
            "UPDATE product_training_task_instances SET status='completed',completion_event_id=?,"
            "revision=revision+1,updated_at=MAX(updated_at,?) WHERE task_instance_id=? AND child_id=? "
            "AND status='in_progress' AND completion_event_id IS NULL RETURNING revision",
            (event_id, now.timestamp(), task_id, child_id),
        ).fetchone()
        if task is None:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "当前计划任务的完成状态已变化")
        event_type, resource_id, resource_version = "task.completed", task_id, task["revision"]
    payload = receipt.model_dump_json(by_alias=True)
    conn.execute(
        "INSERT INTO product_training_completions "
        "(completion_event_id,training_session_id,task_instance_id,child_id,completed_on,ended_at,receipt_json) "
        "VALUES (?,?,?,?,?,?,?)",
        (event_id, training_id, task_id, child_id, receipt.summary.completed_on.isoformat(), ended_at, payload),
    )
    conn.execute(
        "INSERT INTO product_outbox "
        "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
        "VALUES (?,?,?,?,?,?,?)",
        (event_id, event_type, resource_id, child_id, resource_version, ended_at, payload),
    )


class TrainingCompletion:
    def __init__(self, access: ProductAccess, rewards: Rewards | None = None) -> None:
        self.access = access
        self.catalog = ContentCatalog(access.settings, access.clock)
        self.media = RecordingMediaAccess(access)
        self.progress = OverviewAccess(access)
        self.rewards = rewards

    def receipt_with_reward(
        self,
        conn: sqlite3.Connection,
        receipt: CompletionReceipt,
        policies: SettlementPolicies | None,
        now: datetime,
    ) -> CompletionReceipt:
        if policies is None:
            return receipt
        reward = training_reward(conn, str(receipt.child_id), receipt.completion_event_id, policies, now)
        return receipt.model_copy(update={"reward_status": reward.status if reward is not None else "unavailable"})

    def complete(self, session: ActiveSession, training_id: UUID, body: CompleteTraining) -> CompletionReceipt:
        with transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            row = stored_session(conn, training_id)
            child = require_practice_child(conn, self.access, session, row["child_id"], now).activity
            digest = secret_digest(f"{training_id}\n{body.model_dump_json(by_alias=True)}")
            previous = operation_receipt(conn, child.actor_id, body.operation_id)
            if previous is not None:
                receipt, recorded_digest = previous
                if receipt.training_session_id != training_id or recorded_digest != digest:
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作编号已用于另一个完成请求")
                return self.read_reward(conn, child, receipt, now)
            current = current_receipt(conn, training_id)
            if current is None:
                current = self.record(conn, session, row, child, body, now)
            else:
                current = self.read_reward(conn, child, current, now)
            remember_operation(conn, child.actor_id, body.operation_id, current.completion_event_id, digest)
            return current

    def read_reward(
        self, conn: sqlite3.Connection, child: ChildActivity, receipt: CompletionReceipt, now: datetime
    ) -> CompletionReceipt:
        policies = self.rewards.settlement_policies(conn, child, now) if self.rewards is not None else None
        return self.receipt_with_reward(conn, receipt, policies, now)

    def record(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        row: sqlite3.Row,
        child: ChildActivity,
        body: CompleteTraining,
        now: datetime,
    ) -> CompletionReceipt:
        training = view(row)
        if training.status != "active":
            raise ProductError(409, "STATE_TRANSITION_INVALID", "该会话没有可以提交的完成记录")
        if training.revision != body.expected_revision:
            raise ProductError(
                409, "REVISION_CONFLICT", "练习记录已变化，请重新读取", current_revision=training.revision
            )
        require_ended_at(body.ended_at, training.started_at, now)
        validate_intervals(training.active_intervals, row["started_at"], body.ended_at)
        pinned = StartSession(
            child_id=training.child_id,
            task_instance_id=training.task_instance_id,
            content_version_id=training.content_version_id,
        )
        task = assigned_task(conn, child, pinned, now)
        content = approved_material(self.catalog, conn, session, child, training.content_version_id, now)
        policy = content.completion_policy
        if policy is None:
            raise ProductError(409, "TRAINING_INCOMPLETE", "该内容版本暂无获准的训练完成规则")
        if task is not None and (
            task["status"] != "in_progress" or task["completion_policy_id"] != str(policy.completion_policy_id)
        ):
            raise ProductError(409, "STATE_TRANSITION_INVALID", "任务或已批准完成规则无法核对")
        completed, skipped = verify_items(conn, self.media, session, child, training.training_session_id, policy, now)
        intervals = merge_intervals(training.active_intervals)
        zone = ZoneInfo(child.timezone)
        completed_on = body.ended_at.astimezone(zone).date()
        today = now.astimezone(zone).date()
        confirmed_at = self.access.clock()
        reward_policy = self.rewards.approved_policy(conn, child, confirmed_at) if self.rewards is not None else None
        receipt = CompletionReceipt(
            completion_event_id=uuid4(),
            training_session_id=training.training_session_id,
            child_id=training.child_id,
            content_version_id=training.content_version_id,
            task_instance_id=training.task_instance_id,
            task_status="completed" if task is not None else None,
            reward_status=training_availability(reward_policy, body.ended_at),
            ended_at=body.ended_at,
            summary=TrainingSummary(
                effective_duration_ms=sum(interval.end_ms - interval.start_ms for interval in intervals),
                completed_item_count=completed,
                required_item_count=len(policy.required_item_ids),
                skipped_item_count=skipped,
                consecutive_training_days=consecutive_days(conn, child.child_id, today, completed_on),
                completed_on=completed_on,
            ),
        )
        save_completion(conn, receipt, training.revision, INTERVALS.dump_json(intervals, by_alias=True), confirmed_at)
        if reward_policy is not None and receipt.reward_status == "pending":
            record_training_source(conn, child.child_id, receipt.completion_event_id, reward_policy, confirmed_at)
        return receipt

    def read(self, session: ActiveSession, training_id: UUID) -> CompletionReceipt:
        with transaction(self.access.settings) as conn:
            now = self.access.clock()
            row = stored_session(conn, training_id)
            child = require_practice_child(conn, self.access, session, row["child_id"], now).activity
            receipt = current_receipt(conn, training_id)
            if receipt is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "这次训练还没有完成回执")
            return self.read_reward(conn, child, receipt, now)

    def footprints(self, session: ActiveSession, child_id: UUID) -> TrainingFootprints:
        with transaction(self.access.settings) as conn:
            now = self.access.clock()
            child = require_practice_child(conn, self.access, session, str(child_id), now).activity
            footprints = activity(conn, child_id, now.astimezone(ZoneInfo(child.timezone)).date())
            if self.rewards is None:
                return footprints
            policies = self.rewards.settlement_policies(conn, child, now)
            completions = tuple(
                self.receipt_with_reward(conn, receipt, policies, now) for receipt in footprints.completions
            )
            return footprints.model_copy(update={"completions": completions})

    def staff_history(
        self, session: ActiveSession, child_id: UUID, org_id: str, after: UUID | None, limit: int
    ) -> tuple[StaffTrainingHistory, str | None]:
        with transaction(self.access.settings) as conn:
            scope = self.progress.authorize(
                conn, session, str(child_id), org_id, self.access.clock(), include_plan=False
            )
            entries, cursor = training_history(conn, child_id, after, limit)
            return StaffTrainingHistory(
                child_id=child_id, org_id=UUID(org_id), timezone=scope.timezone, entries=entries
            ), cursor
