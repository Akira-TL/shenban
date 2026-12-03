import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.ops_datasets.models import FrozenDataset
from shenban.product.ops_datasets.policy import Action, ProjectScope
from shenban.product.ops_datasets.service import Datasets
from shenban.product.ops_datasets.store import transaction
from shenban.product.ops_training import store
from shenban.product.ops_training.gateway import Scheduler, unavailable
from shenban.product.ops_training.models import (
    Cancel,
    Dispatch,
    Run,
    RunAction,
    RunCreate,
    RunInput,
    RunStatus,
    SchedulerReceipt,
    TrainingOptions,
)
from shenban.product.ops_training.policy import TrainingPolicy


class TrainingRuns:
    def __init__(self, access: ProductAccess, datasets: Datasets, policy: TrainingPolicy, scheduler: Scheduler) -> None:
        self.access, self.datasets, self.policy, self.scheduler = access, datasets, policy, scheduler
        self.authority = datasets.authority

    def scoped_row(self, conn: sqlite3.Connection, scope: ProjectScope, run: UUID) -> sqlite3.Row:
        row = store.run_row(conn, run, scope.approval.project_id)
        if row["org_id"] != str(scope.approval.org_id):
            raise store.missing()
        return row

    def options(self, session: ActiveSession, project: UUID) -> TrainingOptions:
        with transaction(self.access.settings) as conn:
            scope = self.authority.require(conn, session, project, "ops.training.read")
            policy = self.policy.lookup(project, scope.approval.org_id, self.access.clock())
            return TrainingOptions(
                scheduler_configured=self.scheduler.configured() and self.scheduler.input_configured("train"),
                evaluation_input_configured=self.scheduler.input_configured("validation"),
                profiles=tuple(recipe.public() for recipe in policy.recipes) if policy else (),
            )

    def list(
        self,
        session: ActiveSession,
        project: UUID,
        search: str,
        status: RunStatus | None,
        dataset: UUID | None,
        cursor: UUID | None,
        limit: int,
    ) -> tuple[tuple[Run, ...], str | None]:
        with transaction(self.access.settings) as conn:
            scope = self.authority.require(conn, session, project, "ops.training.read")
            before = self.scoped_row(conn, scope, cursor) if cursor else None
            rows = conn.execute(
                "SELECT * FROM ops_training_runs WHERE project_id=? AND org_id=? AND (? IS NULL OR status=?) "
                "AND (instr(lower(name),lower(?))>0 OR instr(run_id,lower(?))>0) "
                "AND (? IS NULL OR ? IN (train_version_id,validation_version_id)) "
                "AND (? IS NULL OR (created_at,run_id)<(?,?)) ORDER BY created_at DESC,run_id DESC LIMIT ?",
                (
                    str(project),
                    str(scope.approval.org_id),
                    status,
                    status,
                    search,
                    search,
                    str(dataset) if dataset else None,
                    str(dataset) if dataset else None,
                    before["created_at"] if before else None,
                    before["created_at"] if before else None,
                    str(cursor) if cursor else None,
                    limit + 1,
                ),
            ).fetchall()
            now = self.access.clock()
            configured = self.scheduler.configured()
            data = tuple(store.view(conn, row, configured, now) for row in rows[:limit])
            return data, str(data[-1].run_id) if len(rows) > limit else None

    def read(self, session: ActiveSession, project: UUID, run: UUID, action: Action = "ops.training.read") -> Run:
        with transaction(self.access.settings) as conn:
            scope = self.authority.require(conn, session, project, action)
            return store.view(
                conn, self.scoped_row(conn, scope, run), self.scheduler.configured(), self.access.clock(), detail=True
            )

    def input_snapshot(self, conn: sqlite3.Connection, scope: ProjectScope, body: RunCreate) -> RunInput:
        if not self.scheduler.configured() or not self.scheduler.input_configured("train"):
            raise unavailable()
        if body.validation_dataset_version_id and not self.scheduler.input_configured("validation"):
            raise ProductError(503, "TRAINING_INPUT_UNAVAILABLE", "独立验证数据凭据未配置")
        policy, recipe = self.policy.recipe(
            body.project_id,
            scope.approval.org_id,
            body.model_family,
            body.code_commit,
            body.parameters,
            self.access.clock(),
        )
        training, _ = self.datasets.frozen(conn, scope, body.train_dataset_version_id, "train")
        evaluation: FrozenDataset | None = None
        if body.validation_dataset_version_id is not None:
            evaluation, _ = self.datasets.frozen(conn, scope, body.validation_dataset_version_id, "validation")
        return RunInput(
            project_id=body.project_id,
            org_id=scope.approval.org_id,
            model_family=body.model_family,
            seed=body.seed,
            code_commit=body.code_commit,
            parameters=body.parameters,
            recipe_ref=recipe.recipe_ref,
            training_policy_ref=policy.approval_ref,
            training=training,
            evaluation_only=evaluation,
        )

    def save_run(
        self,
        conn: sqlite3.Connection,
        scope: ProjectScope,
        name: str,
        inputs: RunInput,
        now: datetime,
        *,
        parent: UUID | None = None,
    ) -> UUID:
        run = uuid4()
        conn.execute(
            "INSERT INTO ops_training_runs (run_id,project_id,org_id,creator_id,name,input_json,input_digest,"
            "train_version_id,validation_version_id,parent_run_id,status,scheduler_health,"
            "revision,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,'pending_dispatch','pending',1,?,?)",
            (
                str(run),
                str(inputs.project_id),
                str(inputs.org_id),
                scope.identity.user_id,
                name,
                inputs.model_dump_json(by_alias=True),
                store.fingerprint(inputs),
                str(inputs.training.dataset_version_id),
                str(inputs.evaluation_only.dataset_version_id) if inputs.evaluation_only else None,
                str(parent) if parent else None,
                now.timestamp(),
                now.timestamp(),
            ),
        )
        return run

    def create(self, session: ActiveSession, body: RunCreate, key: UUID, request_id: str) -> Run:
        action = "ops.training.create"
        with transaction(self.access.settings, write=True) as conn:
            scope = self.authority.require(conn, session, body.project_id, action)
            digest = store.request_digest(body.project_id, body)
            previous = store.previous_operation(conn, scope, "create", key, digest)
            if previous is not None:
                identifier = previous
            else:
                inputs = self.input_snapshot(conn, scope, body)
                now = self.access.clock()
                self.authority.require(conn, session, body.project_id, action)
                identifier = self.save_run(conn, scope, body.name, inputs, now)
                store.remember_operation(conn, scope, "create", key, digest, identifier)
                store.audit(conn, scope, identifier, "training.requested", request_id, now, 1)
        return self.dispatch_created(session, body.project_id, identifier, action)

    def retry(
        self, session: ActiveSession, project: UUID, run: UUID, body: RunAction, key: UUID, request_id: str
    ) -> Run:
        action = "ops.training.retry"
        with transaction(self.access.settings, write=True) as conn:
            scope = self.authority.require(conn, session, project, action)
            old = self.scoped_row(conn, scope, run)
            digest = store.request_digest(run, body)
            previous = store.previous_operation(conn, scope, "retry", key, digest)
            if previous is not None:
                identifier = previous
            else:
                store.check_revision(old, body.expected_revision)
                if old["status"] not in ("failed", "cancelled"):
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "只有失败或已取消的任务可以重试")
                prior = store.inputs(old)
                creation = RunCreate(
                    name=old["name"],
                    project_id=project,
                    model_family=prior.model_family,
                    train_dataset_version_id=prior.training.dataset_version_id,
                    validation_dataset_version_id=prior.evaluation_only.dataset_version_id
                    if prior.evaluation_only
                    else None,
                    seed=prior.seed,
                    code_commit=prior.code_commit,
                    parameters=prior.parameters,
                )
                inputs = self.input_snapshot(conn, scope, creation)
                now = self.access.clock()
                self.authority.require(conn, session, project, action)
                identifier = self.save_run(conn, scope, old["name"], inputs, now, parent=run)
                store.remember_operation(conn, scope, "retry", key, digest, identifier, body.reason)
                store.audit(conn, scope, identifier, "training.retry_requested", request_id, now, 1)
        return self.dispatch_created(session, project, identifier, action)

    def cancel(
        self, session: ActiveSession, project: UUID, run: UUID, body: RunAction, key: UUID, request_id: str
    ) -> Run:
        action = "ops.training.cancel"
        with transaction(self.access.settings, write=True) as conn:
            scope = self.authority.require(conn, session, project, action)
            row = self.scoped_row(conn, scope, run)
            digest = store.request_digest(run, body)
            if store.previous_operation(conn, scope, "cancel", key, digest) is None:
                store.check_revision(row, body.expected_revision)
                if row["status"] in store.TERMINAL:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "训练任务已结束")
                if row["status"] != "cancel_requested":
                    now = self.access.clock()
                    conn.execute(
                        "UPDATE ops_training_runs SET status='cancel_requested',cancel_operation_id=?,"
                        "revision=revision+1,updated_at=? WHERE run_id=?",
                        (str(key), now.timestamp(), str(run)),
                    )
                    store.audit(conn, scope, run, "training.cancel_requested", request_id, now, row["revision"] + 1)
                store.remember_operation(conn, scope, "cancel", key, digest, run, body.reason)
            row = self.scoped_row(conn, scope, run)
            if row["status"] in store.TERMINAL:
                return store.view(conn, row, self.scheduler.configured(), self.access.clock(), detail=True)
            binding, revision = store.binding(row), row["revision"]
            remote_command = Cancel(binding=binding, operation_id=UUID(row["cancel_operation_id"]))
        try:
            receipt = self.scheduler.cancel(binding, remote_command) if self.scheduler.configured() else None
            self.record_remote(run, revision, receipt)
        except ProductError:
            self.mark_unknown(run, revision)
        return self.read(session, project, run, action)

    def original_scope(self, conn: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> ProjectScope:
        identity = self.access.identities.identity(conn, row["creator_id"], now=now)
        action: Action = "ops.training.retry" if row["parent_run_id"] is not None else "ops.training.create"
        scope = self.authority.require_identity(conn, identity, UUID(row["project_id"]), action, now)
        if str(scope.approval.org_id) != row["org_id"]:
            raise store.missing()
        return scope

    def verify_run_policy(self, inputs: RunInput) -> None:
        policy, recipe = self.policy.recipe(
            inputs.project_id,
            inputs.org_id,
            inputs.model_family,
            inputs.code_commit,
            inputs.parameters,
            self.access.clock(),
        )
        if policy.approval_ref != inputs.training_policy_ref or recipe.recipe_ref != inputs.recipe_ref:
            raise ProductError(409, "TRAINING_POLICY_CHANGED", "训练配置已更改，须按现行批准重新申请")

    def dispatch_created(self, session: ActiveSession, project: UUID, run: UUID, action: Action) -> Run:
        try:
            return self.dispatch(session, project, run, action)
        except ProductError as error:
            if error.status not in (401, 403, 404, 409, 410, 422, 503):
                raise
            saved = self.read(session, project, run, action)
            self.mark_unknown(run, saved.revision)
            return self.read(session, project, run, action)

    def resume_dispatch(self, session: ActiveSession, project: UUID, run: UUID) -> Run:
        with transaction(self.access.settings) as conn:
            scope = self.authority.require(conn, session, project, "ops.training.read")
            row = self.scoped_row(conn, scope, run)
            action: Action = "ops.training.retry" if row["parent_run_id"] is not None else "ops.training.create"
        return self.dispatch(session, project, run, action)

    def dispatch(
        self,
        session: ActiveSession,
        project: UUID,
        run: UUID,
        action: Action = "ops.training.create",
    ) -> Run:
        with transaction(self.access.settings) as conn:
            current = self.authority.require(conn, session, project, action)
            row = self.scoped_row(conn, current, run)
            if row["status"] != "pending_dispatch" or not self.scheduler.configured():
                return store.view(conn, row, self.scheduler.configured(), self.access.clock(), detail=True)
            inputs = store.inputs(row)
            self.verify_run_policy(inputs)
            scope = self.original_scope(conn, row, self.access.clock())
            training, _ = self.datasets.frozen(conn, scope, inputs.training.dataset_version_id, "train")
            if training != inputs.training or not self.scheduler.input_configured("train"):
                raise unavailable()
            if inputs.evaluation_only:
                evaluation, _ = self.datasets.frozen(
                    conn, scope, inputs.evaluation_only.dataset_version_id, "validation"
                )
                if evaluation != inputs.evaluation_only or not self.scheduler.input_configured("validation"):
                    raise unavailable()
            revision = row["revision"]
            command = Dispatch(
                binding=store.binding(row),
                input=inputs,
                parent_run_id=UUID(row["parent_run_id"]) if row["parent_run_id"] else None,
            )
        try:
            receipt = self.scheduler.status(command.binding)
            if receipt is None:
                with transaction(self.access.settings) as conn:
                    self.authority.require(conn, session, project, action)
                    latest = store.run_row(conn, run, project)
                    if latest["status"] != "pending_dispatch" or latest["revision"] != revision:
                        return store.view(conn, latest, True, self.access.clock(), detail=True)
                    if store.known_block(conn, latest, self.access.clock()):
                        return store.view(conn, latest, True, self.access.clock(), detail=True)
                    self.verify_run_policy(inputs)
                    self.original_scope(conn, latest, self.access.clock())
                receipt = self.scheduler.submit(command)
            self.record_remote(run, revision, receipt)
        except ProductError:
            self.mark_unknown(run, revision)
        return self.read(session, project, run, action)

    def sync(self, session: ActiveSession, project: UUID, run: UUID) -> Run:
        with transaction(self.access.settings) as conn:
            scope = self.authority.require(conn, session, project, "ops.training.read")
            row = self.scoped_row(conn, scope, run)
            binding, revision = store.binding(row), row["revision"]
            if not self.scheduler.configured():
                return store.view(conn, row, False, self.access.clock(), detail=True)
        try:
            self.record_remote(run, revision, self.scheduler.status(binding))
        except ProductError:
            self.mark_unknown(run, revision)
        return self.read(session, project, run)

    def record_remote(self, run: UUID, expected: int, receipt: SchedulerReceipt | None) -> None:
        with transaction(self.access.settings, write=True) as conn:
            row = store.run_row(conn, run)
            if receipt is None:
                if row["receipt_json"]:
                    store.remember_unknown(conn, row, expected)
            else:
                store.apply_receipt(conn, row, receipt, self.access.clock())

    def mark_unknown(self, run: UUID, expected: int) -> None:
        with transaction(self.access.settings, write=True) as conn:
            store.remember_unknown(conn, store.run_row(conn, run), expected)
