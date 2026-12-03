import sqlite3
from datetime import datetime
from threading import Event
from typing import Literal
from uuid import UUID, uuid4

from shenban.product.collections import repository as collections
from shenban.product.collections.authority import CollectionScope, age_for
from shenban.product.collections.models import CollectionView
from shenban.product.collections.plans.models import CollectionPlanVersion
from shenban.product.collections.samples.authority import attached_source, authorized_collection
from shenban.product.collections.samples.links import active_samples
from shenban.product.collections.samples.repository import sample_row, view as sample_view
from shenban.product.collections.samples.service import Samples
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.grants.consents import current_consents
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.personal_voice import store
from shenban.product.personal_voice.authority import binding_matches, no_consent, require_plan_policy, speaker_evidence
from shenban.product.personal_voice.gateway import VoiceGateway, unavailable
from shenban.product.personal_voice.models import (
    TERMINAL,
    BuildPreview,
    BuildRequest,
    JobCommand,
    JobInput,
    SourceSample,
    VoiceApproval,
    VoiceJob,
)
from shenban.product.personal_voice.reuse.models import ReusedSample
from shenban.product.personal_voice.reuse.service import VoiceReuses
from shenban.product.recording_uploads.authority import request_binding, verify_worker
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.repository import load_recording


def conflict(revision: int) -> ProductError:
    return ProductError(409, "REVISION_CONFLICT", "声线资料已变更，请重新读取当前版本。", current_revision=revision)


def inputs_changed() -> ProductError:
    return ProductError(409, "VOICE_INPUT_CHANGED", "可用于合成的样本、批准或采集计划已变化，请重新核对。")


def source_scope(
    connection: sqlite3.Connection,
    scope: CollectionScope,
    collection: CollectionView,
    now: datetime,
) -> str:
    if collection.kind != "voice":
        raise store.missing()
    if collection.status != "draft":
        raise inputs_changed()
    return speaker_evidence(connection, scope.workspace, collection.consent_id, now)


class VoiceBuilds:
    def __init__(self, samples: Samples) -> None:
        self.samples = samples
        self.access = samples.access
        self.reuses = VoiceReuses(samples)
        self.wake = Event()

    def plan_policy(
        self, connection: sqlite3.Connection, plan: CollectionPlanVersion, gateway: VoiceGateway, now: datetime
    ) -> str:
        policy = self.samples.policies.require(connection, plan, now)
        require_plan_policy(plan, policy, gateway.approval)
        return policy.algorithm_version

    def select_sources(
        self,
        connection: sqlite3.Connection,
        batch: CollectionView,
        plan: CollectionPlanVersion,
        authority: UploadBinding,
        approval: VoiceApproval,
        algorithm: str,
        now: datetime,
    ) -> tuple[SourceSample, ...]:
        linked = active_samples(connection, batch.collection_id, now)
        found: list[SourceSample] = []
        used_recordings: set[str] = set()
        for item in plan.items:
            sample_id = linked.get(item.item_id)
            if sample_id is None:
                continue
            row = sample_row(connection, sample_id)
            if row is None:
                continue
            sample = sample_view(row, confirmed=True)
            if sample.quality is None or sample.quality.algorithm_version != algorithm:
                continue
            original = UploadBinding.model_validate_json(row["authority_json"])
            if not binding_matches(original, authority):
                continue
            try:
                source = attached_source(
                    connection, original, sample.recording_id, now, revision=row["recording_revision"]
                )
                open_recording(self.access.settings, source).close()
            except ProductError as error:
                if error.status in (403, 404, 409, 410):
                    continue
                raise
            if source.view.sample_rate != approval.sample_rate:
                continue
            if source.view.sha256 in used_recordings:
                raise ProductError(409, "VOICE_DUPLICATE_SAMPLE", "合格样本中有重复录音，请替换重复样本。")
            used_recordings.add(source.view.sha256)
            found.append(
                SourceSample(
                    sample_id=sample_id,
                    item_id=item.item_id,
                    recording_id=sample.recording_id,
                    recording_revision=source.view.revision,
                    duration_ms=source.view.duration_ms,
                    algorithm_version=algorithm,
                )
            )
        return tuple(found)

    @staticmethod
    def with_reused_sources(
        connection: sqlite3.Connection,
        plan: CollectionPlanVersion,
        direct: tuple[SourceSample, ...],
        reused: tuple[ReusedSample, ...],
    ) -> tuple[SourceSample, ...]:
        if not reused:
            return direct
        items = {item.item_id: item for item in direct}
        for sample in reused:
            if sample.item_id in items:
                raise inputs_changed()
            items[sample.item_id] = SourceSample(
                sample_id=sample.reuse_id,
                item_id=sample.item_id,
                recording_id=sample.recording_id,
                recording_revision=sample.recording_revision,
                duration_ms=sample.quality.metrics.duration_ms,
                algorithm_version=sample.quality.algorithm_version,
            )
        used: set[str] = set()
        for item in items.values():
            digest = load_recording(connection, str(item.recording_id)).view.sha256
            if digest in used:
                raise ProductError(409, "VOICE_DUPLICATE_SAMPLE", "合格样本中有重复录音，请替换重复样本。")
            used.add(digest)
        return tuple(items[item.item_id] for item in plan.items if item.item_id in items)

    def freeze(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        scope: CollectionScope,
        batch: CollectionView,
        now: datetime,
    ) -> JobInput:
        source_scope(connection, scope, batch, now)
        gateway = VoiceGateway.configured()
        if gateway is None or not gateway.active(now):
            raise unavailable()
        plan = self.samples.allowed_plan(connection, session, scope, batch)
        algorithm = self.plan_policy(connection, plan, gateway, now)
        authority = request_binding(connection, self.access, session, str(batch.child_id), "voice_synthesis")
        selected = self.select_sources(connection, batch, plan, authority, gateway.approval, algorithm, now)
        policy = self.samples.policies.require(connection, plan, now)
        reuses = self.reuses.authorized(connection, session, scope, batch, plan, policy, now, approval=gateway.approval)
        selected = self.with_reused_sources(connection, plan, selected, tuple(entry.sample for entry in reuses))
        return JobInput(
            approval=gateway.approval,
            authority=authority,
            consent_id=batch.consent_id,
            collection_revision=batch.revision,
            samples=selected,
            reuses=tuple(entry.reader for entry in reuses),
        )

    @staticmethod
    def enough(inputs: JobInput) -> bool:
        return (
            len(inputs.samples) >= inputs.approval.minimum_samples
            and sum(item.duration_ms for item in inputs.samples) >= inputs.approval.minimum_duration_ms
        )

    def job_view(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        row: sqlite3.Row,
        batch: CollectionView,
    ) -> VoiceJob:
        if (row["collection_id"], row["child_id"], row["consent_id"]) != (
            str(batch.collection_id),
            str(batch.child_id),
            str(batch.consent_id),
        ):
            raise store.missing()
        inputs = JobInput.model_validate_json(row["input_json"])
        job = store.view(row, inputs)
        if job.status != "succeeded" or job.consent_id != inputs.consent_id:
            return job
        try:
            current = request_binding(connection, self.access, session, str(job.child_id), "voice_synthesis")
        except ProductError as error:
            if error.status not in (403, 404, 409, 410, 503):
                raise
            return job
        if not binding_matches(inputs.authority, current):
            return job
        return store.with_ready_event(connection, job)

    def preview(self, session: ActiveSession, identifier: UUID) -> BuildPreview:
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            scope, batch = authorized_collection(connection, self.access, session, identifier, now)
            source_scope(connection, scope, batch, now)
            latest = store.latest(connection, identifier)
            job = self.job_view(connection, session, latest, batch) if latest is not None else None
            values = BuildPreview(
                collection_id=identifier,
                child_id=batch.child_id,
                consent_id=batch.consent_id,
                collection_revision=batch.revision,
                latest_job=job,
            )
            try:
                inputs = self.freeze(connection, session, scope, batch, now)
            except ProductError as error:
                if error.status not in (409, 410, 503):
                    raise
                return values.model_copy(update={"reason": error.message})
            reason = self.build_reason(inputs, latest)
            return values.model_copy(
                update={
                    "available": reason is None,
                    "reason": reason,
                    "sample_count": len(inputs.samples),
                    "minimum_samples": inputs.approval.minimum_samples,
                    "sample_rate": inputs.approval.sample_rate,
                }
            )

    def build_reason(self, inputs: JobInput, previous: sqlite3.Row | None) -> str | None:
        if not self.enough(inputs):
            return "有效确认样本的数量或累计时长尚未达到获准服务要求。"
        if previous is None:
            return None
        if previous["status"] not in TERMINAL:
            return "已有一项声线生成任务，请查看执行状态。"
        if previous["status"] == "succeeded":
            original = JobInput.model_validate_json(previous["input_json"])
            if (original.samples, original.approval) == (inputs.samples, inputs.approval):
                return "这组样本已经生成声线，可在声音选择页查看。"
        return None

    def schedule(
        self,
        connection: sqlite3.Connection,
        scope: CollectionScope,
        batch: CollectionView,
        inputs: JobInput,
        parent: UUID | None,
        key: UUID,
        binding: str,
        request_id: str,
        now: datetime,
    ) -> VoiceJob:
        reason = self.build_reason(inputs, store.latest(connection, batch.collection_id))
        if reason:
            code = "INSUFFICIENT_SAMPLES" if not self.enough(inputs) else "STATE_TRANSITION_INVALID"
            raise ProductError(409, code, reason)
        identifier, actor = uuid4(), scope.workspace.activity.actor_id
        stamp = now.timestamp()
        connection.execute(
            "INSERT INTO product_voice_jobs(job_id,child_id,collection_id,consent_id,actor_id,parent_job_id,"
            "input_json,status,revision,available_at,created_at,updated_at,request_id) "
            "VALUES (?,?,?,?,?,?,?,'queued',1,?,?,?,?)",
            (
                str(identifier),
                str(batch.child_id),
                str(batch.collection_id),
                str(batch.consent_id),
                actor,
                str(parent) if parent is not None else None,
                inputs.model_dump_json(),
                stamp,
                stamp,
                stamp,
                request_id,
            ),
        )
        store.remember(connection, actor, key, binding, identifier)
        store.audit(
            connection,
            actor,
            batch.child_id,
            "voice_job",
            identifier,
            "voice.build_requested",
            ("status",),
            1,
            request_id,
            now,
        )
        row = store.job_row(connection, identifier)
        if row is None:
            raise unavailable()
        return store.view(row, inputs)

    def create(
        self, session: ActiveSession, identifier: UUID, body: BuildRequest, key: UUID, request_id: str
    ) -> VoiceJob:
        binding = f"build/{identifier}/{body.model_dump_json()}"
        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            scope, batch = authorized_collection(connection, self.access, session, identifier, now)
            source_scope(connection, scope, batch, now)
            if body.consent_id != batch.consent_id:
                raise no_consent()
            actor = scope.workspace.activity.actor_id
            prior = store.operation(connection, actor, key, binding)
            if prior is not None:
                return self.owned(connection, session, store.job_row(connection, prior), now)[0]
            if batch.revision != body.expected_revision:
                raise conflict(batch.revision)
            inputs = self.freeze(connection, session, scope, batch, now)
            return self.schedule(connection, scope, batch, inputs, None, key, binding, request_id, now)

    def owned(
        self, connection: sqlite3.Connection, session: ActiveSession, row: sqlite3.Row | None, now: datetime
    ) -> tuple[VoiceJob, CollectionScope, CollectionView]:
        if row is None:
            raise store.missing()
        scope, batch = authorized_collection(connection, self.access, session, UUID(row["collection_id"]), now)
        source_scope(connection, scope, batch, now)
        return self.job_view(connection, session, row, batch), scope, batch

    def job(self, session: ActiveSession, identifier: UUID) -> VoiceJob | None:
        with transaction(self.access.settings) as connection:
            row = store.job_row(connection, identifier)
            return self.owned(connection, session, row, self.access.clock())[0] if row is not None else None

    def read(self, session: ActiveSession, identifier: UUID) -> VoiceJob:
        job = self.job(session, identifier)
        if job is None:
            raise store.missing()
        return job

    def command(
        self,
        session: ActiveSession,
        identifier: UUID,
        action: Literal["cancel", "retry"],
        body: JobCommand,
        key: UUID,
        request_id: str,
    ) -> VoiceJob:
        binding = f"{action}/{identifier}/{body.model_dump_json(exclude={'reason'})}"
        if body.reason is not None:
            binding = f"{binding}/{secret_digest(body.reason)}"
        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            job, scope, batch = self.owned(connection, session, store.job_row(connection, identifier), now)
            actor = scope.workspace.activity.actor_id
            prior = store.operation(connection, actor, key, binding)
            if prior is not None:
                return self.owned(connection, session, store.job_row(connection, prior), now)[0]
            if job.revision != body.expected_revision:
                raise conflict(job.revision)
            if action == "retry" and job.status == "failed":
                inputs = self.freeze(connection, session, scope, batch, now)
                return self.schedule(connection, scope, batch, inputs, identifier, key, binding, request_id, now)
            if action != "cancel" or job.status in TERMINAL:
                raise ProductError(409, "STATE_TRANSITION_INVALID", "当前声线任务状态不允许此操作。")
            updated = connection.execute(
                "UPDATE product_voice_jobs SET status=CASE WHEN contacted=0 AND lease_id IS NULL THEN 'cancelled' "
                "ELSE 'cancel_requested' END, progress=NULL,error_code=NULL,revision=revision+1,"
                "updated_at=?,available_at=? WHERE job_id=? RETURNING status,revision",
                (now.timestamp(), now.timestamp(), str(identifier)),
            ).fetchone()
            store.remember(connection, actor, key, binding, identifier)
            store.audit(
                connection,
                actor,
                batch.child_id,
                "voice_job",
                identifier,
                "voice.cancel_requested",
                ("status",),
                updated[1],
                request_id,
                now,
            )
            return job.model_copy(
                update={
                    "status": updated[0],
                    "progress": None,
                    "error_code": None,
                    "revision": updated[1],
                    "updated_at": now,
                }
            )

    def revalidate(
        self, connection: sqlite3.Connection, identifier: UUID, inputs: JobInput, gateway: VoiceGateway, now: datetime
    ) -> str:
        authority = verify_worker(connection, self.access, inputs.authority)
        evidence = speaker_evidence(connection, authority, inputs.consent_id, now)
        if not gateway.active(now) or gateway.approval != inputs.approval:
            raise inputs_changed()
        if inputs.approval.data_origin == "real":
            active_gateway = VoiceGateway.configured()
            if active_gateway is None or active_gateway.approval != inputs.approval:
                raise inputs_changed()
        activity = authority.activity
        consents = current_consents(
            connection, activity.primary_guardian_id, activity.child_id, activity.data_origin, now
        )
        scope = CollectionScope(authority, age_for(connection, activity, now), consents)
        batch = collections.find(connection, scope, now, identifier=identifier)
        if batch is None or batch.status != "draft" or batch.revision != inputs.collection_revision:
            raise inputs_changed()
        identity = self.access.identities.identity(connection, inputs.authority.actor_id, now=now)
        plan = self.samples.plans.require_for_identity(
            identity,
            batch.collection_plan_version_id,
            "voice",
            authority.activity.data_origin,
            scope.age_years,
            connection=connection,
        )
        algorithm = self.plan_policy(connection, plan, gateway, now)
        selected = self.select_sources(connection, batch, plan, inputs.authority, gateway.approval, algorithm, now)
        if inputs.reuses:
            policy = self.samples.policies.require(connection, plan, now)
            targets = {item.item_id: item for item in plan.items}
            current = {
                sample.reuse_id: (sample, original)
                for sample, original in self.reuses.candidates_for_batch(
                    connection, scope, batch, policy, now, approval=gateway.approval
                )
            }
            used: list[ReusedSample] = []
            for reader in inputs.reuses:
                entry = current.get(reader.reuse_id)
                if entry is None or reader.recognition.session_id != inputs.authority.session_id:
                    raise inputs_changed()
                sample, original = entry
                if reader.approval_binding != sample.approval_binding:
                    raise inputs_changed()
                source_item = self.reuses.originals.plan_item(connection, scope, identity, original)
                target = targets.get(sample.item_id)
                if target is None or not self.reuses.originals.matches(source_item, target):
                    raise inputs_changed()
                self.reuses.originals.verified_reader(connection, original, reader, now)
                used.append(sample)
            selected = self.with_reused_sources(connection, plan, selected, tuple(used))
        if selected != inputs.samples:
            raise inputs_changed()
        return evidence
