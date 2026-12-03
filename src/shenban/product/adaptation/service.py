import hashlib
import sqlite3
from datetime import datetime
from threading import Event
from uuid import UUID

from shenban.product.adaptation import inputs, repository
from shenban.product.adaptation.events import with_ready_event
from shenban.product.adaptation.models import (
    Action,
    AdaptationCommand,
    AdaptationJob,
    BuildPreview,
    BuildRequest,
    CommandAction,
    FrozenJobInput,
)
from shenban.product.adaptation.policy import approved_policy, require_runtime
from shenban.product.adaptation.repository import Operation, StoredJob
from shenban.product.collections import repository as collections
from shenban.product.collections.authority import CollectionScope, age_for, denied
from shenban.product.collections.models import CollectionView
from shenban.product.collections.samples.authority import authorized_collection, inactive, missing
from shenban.product.collections.samples.service import Samples
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.identity.models import ActiveSession
from shenban.product.recognition_profiles import versions
from shenban.product.recording_uploads.authority import request_binding, verify_worker


def revision_conflict(current: int) -> ProductError:
    return ProductError(409, "REVISION_CONFLICT", "采集或任务状态已经变化，请重新核对。", current_revision=current)


def repeat_conflict() -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", "这份采集批次已经有适配任务在执行，请查看当前任务。")


def changed_inputs() -> ProductError:
    return ProductError(409, "ADAPTATION_INPUT_CHANGED", "原样本或适配条件已变化，请核对后重新提交。")


def verify_coverage(frozen: FrozenJobInput, excluded_long_recording: bool) -> None:
    counts, policy = frozen.summary, frozen.policy
    if (
        counts.training_samples < policy.minimum_training_samples
        or counts.validation_samples != len(policy.validation_item_ids)
        or counts.test_samples != len(policy.test_item_ids)
    ):
        if excluded_long_recording:
            raise ProductError(
                409, "ADAPTATION_SAMPLE_TOO_LONG", "适配可用样本不足，部分录音超过当前模型单条 30 秒的输入范围。"
            )
        raise ProductError(409, "ADAPTATION_INSUFFICIENT_SAMPLES", "有效训练样本不足，或仍有独立验证和复测题未确认。")


class Adaptation:
    def __init__(self, samples: Samples) -> None:
        self.samples = samples
        self.access = samples.access
        self.wake = Event()
        with connect(self.access.settings) as connection:
            connection.executescript(repository.SCHEMA)
            versions.initialize(connection)

    def eligible(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        scope: CollectionScope,
        collection: CollectionView,
        now: datetime,
        *,
        only: frozenset[UUID] | None = None,
    ) -> tuple[FrozenJobInput, bool]:
        if collection.kind != "recognition":
            raise denied()
        if collection.status != "draft":
            raise inactive()
        plan = self.samples.plans.require(
            session,
            collection.collection_plan_version_id,
            collection.kind,
            scope.workspace.activity.data_origin,
            scope.age_years,
            connection=connection,
        )
        policy = approved_policy(plan, now)
        self.samples.policies.require(connection, plan, now)
        authority = request_binding(
            connection, self.access, session, str(collection.child_id), "recognition_adaptation"
        )
        selected = inputs.select(connection, self.access.settings, collection, plan, policy, authority, now, only=only)
        frozen = FrozenJobInput(authority=authority, policy=policy, samples=selected.samples)
        return frozen, selected.excluded_long_recording

    def preview(self, session: ActiveSession, identifier: UUID) -> BuildPreview:
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            scope, collection = authorized_collection(connection, self.access, session, identifier, now)
            last = repository.latest(connection, identifier, active=True) or repository.latest(connection, identifier)
            latest = None
            if last is not None and (last.view.child_id, last.view.consent_id) == (
                collection.child_id,
                collection.consent_id,
            ):
                latest = with_ready_event(connection, last.view)
            preview = BuildPreview(
                collection_id=identifier,
                child_id=collection.child_id,
                consent_id=collection.consent_id,
                collection_revision=collection.revision,
                latest_job=latest,
            )
            try:
                frozen, excluded_long_recording = self.eligible(connection, session, scope, collection, now)
                counts, policy = frozen.summary, frozen.policy
                preview = preview.model_copy(
                    update={
                        "training_samples": counts.training_samples,
                        "validation_samples": counts.validation_samples,
                        "test_samples": counts.test_samples,
                        "minimum_training_samples": policy.minimum_training_samples,
                        "required_validation_samples": len(policy.validation_item_ids),
                        "required_test_samples": len(policy.test_item_ids),
                    }
                )
                self.admit(connection, identifier, frozen, excluded_long_recording)
            except ProductError as error:
                return preview.model_copy(update={"reason": error.message, "error_code": error.code})
            return preview.model_copy(update={"available": True})

    @staticmethod
    def admit(
        connection: sqlite3.Connection, collection: UUID, frozen: FrozenJobInput, excluded_long_recording: bool
    ) -> None:
        if repository.latest(connection, collection, active=True) is not None:
            raise repeat_conflict()
        verify_coverage(frozen, excluded_long_recording)
        if repository.equivalent_candidate(connection, collection, frozen):
            raise ProductError(409, "ADAPTATION_ALREADY_VALIDATED", "当前样本已经生成通过验证的候选档案。")
        require_runtime(frozen.policy)

    def owned(
        self, connection: sqlite3.Connection, session: ActiveSession, job: StoredJob, now: datetime
    ) -> tuple[CollectionScope, CollectionView]:
        if repository.erasing(connection, job.view.job_id):
            raise missing()
        scope, collection = authorized_collection(connection, self.access, session, job.view.collection_id, now)
        if collection.child_id != job.view.child_id or collection.consent_id != job.view.consent_id:
            raise missing()
        return scope, collection

    def job(self, session: ActiveSession, job_id: UUID) -> AdaptationJob | None:
        with transaction(self.access.settings) as connection:
            stored = repository.lookup(connection, job_id)
            if stored is not None:
                self.owned(connection, session, stored, self.access.clock())
                return with_ready_event(connection, stored.view)
            return None

    def repeated(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        actor: str,
        key: UUID,
        action: Action,
        target: UUID,
        digest: str,
        now: datetime,
    ) -> StoredJob | None:
        previous = repository.operation(connection, actor, key)
        if previous is None:
            return None
        if (previous.action, previous.target, previous.digest) != (action, target, digest):
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作标识已用于不同的适配请求。")
        stored = repository.lookup(connection, previous.job)
        if stored is None:
            raise missing()
        self.owned(connection, session, stored, now)
        return stored

    def build(
        self,
        session: ActiveSession,
        identifier: UUID,
        body: BuildRequest,
        key: UUID,
        request_id: str,
    ) -> AdaptationJob:
        digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            scope, collection = authorized_collection(connection, self.access, session, identifier, now)
            if collection.kind != "recognition" or body.consent_id != collection.consent_id:
                raise denied()
            actor = scope.workspace.activity.actor_id
            repeated = self.repeated(connection, session, actor, key, "build", identifier, digest, now)
            if repeated is not None:
                return repeated.view
            if body.expected_revision != collection.revision:
                raise revision_conflict(collection.revision)
            frozen, excluded_long_recording = self.eligible(connection, session, scope, collection, now)
            self.admit(connection, identifier, frozen, excluded_long_recording)
            stored = repository.insert(connection, collection, frozen, now, request_id)
            repository.remember(connection, actor, key, Operation("build", identifier, digest, stored.view.job_id))
            return stored.view

    def command(
        self,
        session: ActiveSession,
        job_id: UUID,
        action: CommandAction,
        body: AdaptationCommand,
        key: UUID,
        request_id: str,
    ) -> AdaptationJob:
        digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            current = repository.lookup(connection, job_id)
            if current is None:
                raise missing()
            now = self.access.clock()
            scope, collection = self.owned(connection, session, current, now)
            actor = scope.workspace.activity.actor_id
            repeated = self.repeated(connection, session, actor, key, action, job_id, digest, now)
            if repeated is not None:
                return repeated.view
            if body.expected_revision != current.view.revision:
                raise revision_conflict(current.view.revision)
            if action == "cancel":
                changed = self.cancel(connection, current, now, request_id, actor)
            else:
                if current.view.status not in ("failed", "cancelled"):
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "只有失败或已取消的适配任务可以重试。")
                hold = frozenset(sample.item_id for sample in current.frozen.samples)
                frozen, excluded_long_recording = self.eligible(connection, session, scope, collection, now, only=hold)
                if frozen.policy != current.frozen.policy or frozen.samples != current.frozen.samples:
                    raise changed_inputs()
                self.admit(connection, collection.collection_id, frozen, excluded_long_recording)
                changed = repository.insert(connection, collection, frozen, now, request_id, parent=job_id)
            repository.remember(connection, actor, key, Operation(action, job_id, digest, changed.view.job_id))
            return changed.view

    @staticmethod
    def cancel(
        connection: sqlite3.Connection, current: StoredJob, now: datetime, request_id: str, actor: str
    ) -> StoredJob:
        view = current.view
        if view.status == "queued":
            return repository.transition(connection, current, "cancelled", now, request_id=request_id, actor_id=actor)
        if view.status == "running":
            return repository.transition(
                connection,
                current,
                "cancelling",
                now,
                phase=view.phase,
                claim=current.claim,
                request_id=request_id,
                actor_id=actor,
            )
        raise ProductError(409, "STATE_TRANSITION_INVALID", "当前适配任务不接受新的取消请求。")

    def verify(self, connection: sqlite3.Connection, stored: StoredJob, now: datetime) -> None:
        frozen, view = stored.frozen, stored.view
        if repository.erasing(connection, view.job_id):
            raise denied()
        authority = frozen.authority
        workspace = verify_worker(connection, self.access, authority)
        age = age_for(connection, workspace.activity, now)
        scope = CollectionScope(workspace, age, authority.consent_bindings)
        collection = collections.find(connection, scope, now, identifier=view.collection_id)
        if (
            collection is None
            or collection.status != "draft"
            or collection.consent_id != view.consent_id
            or collection.collection_plan_version_id != frozen.policy.plan_version_id
        ):
            raise changed_inputs()
        identity = self.access.identities.identity(connection, authority.actor_id, now=now)
        plan = self.samples.plans.require_for_identity(
            identity,
            collection.collection_plan_version_id,
            collection.kind,
            workspace.activity.data_origin,
            age,
            connection=connection,
        )
        self.samples.policies.require(connection, plan, now)
        if approved_policy(plan, now) != frozen.policy:
            raise changed_inputs()
        holding = frozenset(sample.item_id for sample in frozen.samples)
        fresh = inputs.select(
            connection, self.access.settings, collection, plan, frozen.policy, authority, now, only=holding
        )
        if fresh.samples != frozen.samples:
            raise changed_inputs()
