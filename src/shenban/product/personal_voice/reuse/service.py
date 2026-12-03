import hashlib
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.collections.authority import CollectionScope, scope_for
from shenban.product.collections.models import CollectionView
from shenban.product.collections.plans.models import CollectionPlanVersion
from shenban.product.collections.sample_quality.models import QualityPolicy
from shenban.product.collections.sample_quality.signal import assess_recording
from shenban.product.collections.samples.authority import authorized_collection
from shenban.product.collections.samples.links import active_samples
from shenban.product.collections.samples.service import Samples
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.personal_voice.authority import no_consent, require_plan_policy, speaker_evidence
from shenban.product.personal_voice.gateway import VoiceGateway
from shenban.product.personal_voice.models import VoiceApproval
from shenban.product.personal_voice.reuse import store
from shenban.product.personal_voice.reuse.models import (
    ConfirmReuse,
    RemoveReuse,
    ReuseCandidate,
    ReuseDirectory,
    ReuseOutcome,
    ReusePlan,
    ReuseReadAuthority,
    ReusedSample,
    ReusedSamples,
    StoredReuse,
)
from shenban.product.personal_voice.reuse.source import Original, OriginalRecordings, unavailable_source
from shenban.product.personal_voice.store import audit
from shenban.product.recordings.files import open_recording

INACCESSIBLE = frozenset((401, 403, 404, 409, 410))


@dataclass(frozen=True)
class AuthorizedReuse:
    sample: ReusedSample
    original: Original
    reader: ReuseReadAuthority


def conflict(revision: int) -> ProductError:
    return ProductError(409, "REVISION_CONFLICT", "采集批次已变化，请重新核对。", current_revision=revision)


def unavailable_reuse() -> ProductError:
    return ProductError(503, "VOICE_REUSE_UNAVAILABLE", "当前没有获准复用识别录音的个人声线服务及采集计划。")


def approval_binding(approval: VoiceApproval | None) -> str | None:
    return secret_digest(approval.model_dump_json()) if approval is not None else None


def matches_policy(sample: StoredReuse, policy: QualityPolicy, binding: str | None) -> bool:
    return (
        sample.approval_binding == binding
        and (sample.policy_ref, sample.policy_version) == (policy.policy_ref, policy.version)
        and sample.quality.status == "accepted"
        and sample.quality.algorithm_version == policy.algorithm_version
    )


class VoiceReuses:
    def __init__(self, samples: Samples) -> None:
        self.samples, self.access = samples, samples.access
        self.originals = OriginalRecordings(samples)
        with connect(self.access.settings) as connection:
            connection.executescript(store.SCHEMA)

    def require_voice(
        self,
        connection: sqlite3.Connection,
        scope: CollectionScope,
        now: datetime,
    ) -> UUID:
        consent = scope.consent("voice")
        if consent is None:
            raise no_consent()
        speaker_evidence(connection, scope.workspace, consent, now)
        return consent

    def reuse_approval(
        self, scope: CollectionScope, now: datetime, plan_id: UUID | None = None
    ) -> VoiceApproval | None:
        if scope.workspace.activity.data_origin == "synthetic":
            if not self.access.settings.allow_synthetic_data:
                raise unavailable_reuse()
            return None
        gateway = VoiceGateway.configured()
        if (
            gateway is None
            or not gateway.active(now)
            or gateway.approval.data_origin != "real"
            or not gateway.approval.recognition_reuse_allowed
            or (plan_id is not None and plan_id != gateway.approval.plan_version_id)
        ):
            raise unavailable_reuse()
        return gateway.approval

    def batch(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
        now: datetime,
    ) -> tuple[CollectionScope, CollectionView]:
        scope, batch = authorized_collection(connection, self.access, session, identifier, now)
        if (
            batch.kind != "voice"
            or batch.status != "draft"
            or self.require_voice(connection, scope, now) != batch.consent_id
        ):
            raise unavailable_source()
        return scope, batch

    def plans(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        scope: CollectionScope,
        now: datetime,
        *,
        approval: VoiceApproval | None = None,
    ) -> tuple[CollectionPlanVersion, ...]:
        approved = self.samples.plans.available(
            session,
            "voice",
            scope.workspace.activity.data_origin,
            scope.age_years,
            connection=connection,
        )
        allowed = []
        for plan in approved:
            if approval is not None and plan.collection_plan_version_id != approval.plan_version_id:
                continue
            try:
                policy = self.samples.policies.require(connection, plan, now)
                if approval is not None:
                    require_plan_policy(plan, policy, approval)
            except ProductError as error:
                if error.status not in (409, 410, 503):
                    raise
            else:
                allowed.append(plan)
        return tuple(allowed)

    def directory(
        self,
        session: ActiveSession,
        child: UUID,
        plan_id: UUID | None,
    ) -> ReuseDirectory:
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            scope = scope_for(connection, self.access, session, child, now)
            consent = self.require_voice(connection, scope, now)
            approval = self.reuse_approval(scope, now, plan_id)
            plans = self.plans(connection, session, scope, now, approval=approval)
            plan = None
            if plan_id is not None:
                plan = self.samples.plans.require(
                    session,
                    plan_id,
                    "voice",
                    scope.workspace.activity.data_origin,
                    scope.age_years,
                    connection=connection,
                )
                policy = self.samples.policies.require(connection, plan, now)
                if approval is not None:
                    require_plan_policy(plan, policy, approval)
                if all(item.collection_plan_version_id != plan_id for item in plans):
                    plans += (plan,)
            elif len(plans) == 1:
                plan = plans[0]
            candidates = self.candidates(connection, session, scope, plan, now) if plan is not None else ()
            return ReuseDirectory(
                child_id=child,
                consent_id=consent,
                plans=tuple(ReusePlan(version_id=item.collection_plan_version_id, title=item.title) for item in plans),
                plan_version_id=plan.collection_plan_version_id if plan is not None else None,
                candidates=candidates,
            )

    def candidates(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        scope: CollectionScope,
        plan: CollectionPlanVersion,
        now: datetime,
    ) -> tuple[ReuseCandidate, ...]:
        recognition = scope.consent("recognition")
        if recognition is None:
            return ()
        policy = self.samples.policies.require(connection, plan, now)
        rows = connection.execute(
            "SELECT s.sample_id,s.revision FROM product_collection_confirmed_items i "
            "JOIN product_collection_samples s ON s.sample_id=i.sample_id AND s.collection_id=i.collection_id "
            "JOIN product_collections c ON c.collection_id=i.collection_id "
            "WHERE c.child_id=? AND c.kind='recognition' AND c.consent_id=? AND c.status='draft' "
            "ORDER BY s.sequence DESC",
            (scope.workspace.activity.child_id, str(recognition)),
        )
        result: list[ReuseCandidate] = []
        for identifier, revision in rows:
            try:
                original = self.originals.validated(connection, scope, UUID(identifier), revision, now)
                if original.recording.view.sample_rate != policy.sample_rate:
                    continue
                item = self.originals.plan_item(connection, scope, session.identity, original)
                self.originals.reader(connection, session, original, original.sample_id)
            except ProductError as error:
                if error.status in INACCESSIBLE:
                    continue
                raise
            for target in plan.items:
                if self.originals.matches(item, target):
                    result.append(
                        ReuseCandidate(
                            source_sample_id=original.sample_id,
                            source_revision=original.revision,
                            recording_id=UUID(original.recording.view.recording_id),
                            item_id=target.item_id,
                            text=target.text,
                            duration_ms=original.recording.view.duration_ms,
                        )
                    )
        return tuple(result)

    def candidates_for_batch(
        self,
        connection: sqlite3.Connection,
        scope: CollectionScope,
        batch: CollectionView,
        policy: QualityPolicy,
        now: datetime,
        *,
        approval: VoiceApproval | None,
    ) -> tuple[tuple[StoredReuse, Original], ...]:
        real = scope.workspace.activity.data_origin == "real"
        if real and (
            approval is None
            or approval.data_origin != "real"
            or not approval.recognition_reuse_allowed
            or approval.plan_version_id != batch.collection_plan_version_id
        ):
            return ()
        expected = approval_binding(approval) if real else None
        direct = active_samples(connection, batch.collection_id, now)
        result: list[tuple[StoredReuse, Original]] = []
        for sample in store.active(connection, batch.collection_id):
            if (
                sample.item_id in direct
                or sample.child_id != batch.child_id
                or sample.collection_id != batch.collection_id
                or sample.consent_id != batch.consent_id
                or not matches_policy(sample, policy, expected)
            ):
                continue
            try:
                original = self.originals.validated(
                    connection, scope, sample.source_sample_id, sample.source_revision, now
                )
            except ProductError as error:
                if error.status in INACCESSIBLE:
                    continue
                raise
            if (
                self.originals.matches_snapshot(sample, original)
                and original.recording.view.sample_rate == policy.sample_rate
            ):
                result.append((sample, original))
        return tuple(result)

    def authorized(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        scope: CollectionScope,
        batch: CollectionView,
        plan: CollectionPlanVersion,
        policy: QualityPolicy,
        now: datetime,
        *,
        approval: VoiceApproval | None,
    ) -> tuple[AuthorizedReuse, ...]:
        targets = {item.item_id: item for item in plan.items}
        result = []
        for sample, original in self.candidates_for_batch(connection, scope, batch, policy, now, approval=approval):
            target = targets.get(sample.item_id)
            if target is None:
                continue
            try:
                original_item = self.originals.plan_item(connection, scope, session.identity, original)
                if not self.originals.matches(original_item, target):
                    continue
                reader = self.originals.reader(connection, session, original, sample.reuse_id)
            except ProductError as error:
                if error.status in INACCESSIBLE:
                    continue
                raise
            result.append(
                AuthorizedReuse(
                    sample, original, reader.model_copy(update={"approval_binding": sample.approval_binding})
                )
            )
        return tuple(result)

    def list(self, session: ActiveSession, identifier: UUID) -> ReusedSamples:
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            scope, batch = self.batch(connection, session, identifier, now)
            try:
                approval = self.reuse_approval(scope, now, batch.collection_plan_version_id)
            except ProductError as error:
                if error.code != "VOICE_REUSE_UNAVAILABLE":
                    raise
                return ReusedSamples(
                    child_id=batch.child_id, collection_id=identifier, revision=batch.revision, samples=()
                )
            plan = self.samples.allowed_plan(connection, session, scope, batch)
            policy = self.samples.policies.require(connection, plan, now)
            if approval is not None:
                require_plan_policy(plan, policy, approval)
            visible = self.authorized(connection, session, scope, batch, plan, policy, now, approval=approval)
            return ReusedSamples(
                child_id=batch.child_id,
                collection_id=identifier,
                revision=batch.revision,
                samples=tuple(item.sample for item in visible),
            )

    def still_authorized(
        self,
        connection: sqlite3.Connection,
        scope: CollectionScope,
        reader: ReuseReadAuthority,
        now: datetime,
    ) -> bool:
        sample = store.find(connection, reader.reuse_id)
        activity = scope.workspace.activity
        if (
            sample is None
            or str(sample.child_id) != activity.child_id
            or sample.consent_id != scope.consent("voice")
            or reader.permit.resource_id != str(sample.recording_id)
            or sample.approval_binding != reader.approval_binding
            or (activity.data_origin == "real" and reader.approval_binding is None)
        ):
            return False
        try:
            original = self.originals.validated(connection, scope, sample.source_sample_id, sample.source_revision, now)
        except ProductError as error:
            if error.status in INACCESSIBLE:
                return False
            raise
        return self.originals.matches_snapshot(sample, original)

    def confirm(
        self,
        session: ActiveSession,
        identifier: UUID,
        body: ConfirmReuse,
        key: UUID,
        request_id: str,
    ) -> ReuseOutcome:
        digest = hashlib.sha256(f"confirm/{identifier}/{body.model_dump_json()}".encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            scope, batch = self.batch(connection, session, identifier, now)
            approval = self.reuse_approval(scope, now, batch.collection_plan_version_id)
            actor = scope.workspace.activity.actor_id
            prior = self.prior(connection, actor, key, digest, batch)
            plan = self.samples.allowed_plan(connection, session, scope, batch)
            policy = self.samples.policies.require(connection, plan, now)
            if approval is not None:
                require_plan_policy(plan, policy, approval)
            binding = approval_binding(approval)
            target = next((item for item in plan.items if item.item_id == body.item_id), None)
            original = self.originals.validated(connection, scope, body.source_sample_id, body.source_revision, now)
            original_item = self.originals.plan_item(connection, scope, session.identity, original)
            if target is None or not self.originals.matches(original_item, target):
                raise ProductError(422, "VOICE_REUSE_ITEM_MISMATCH", "这份录音对应的获准内容版本与声线计划题目不一致。")
            reuse_id = uuid4()
            self.originals.reader(connection, session, original, reuse_id)
            if prior is not None:
                result = ReuseOutcome.model_validate_json(prior)
                current = store.find(connection, result.sample.reuse_id)
                return result.model_copy(
                    update={
                        "confirmed": result.confirmed
                        and current is not None
                        and matches_policy(current, policy, binding),
                        "collection_revision": batch.revision,
                    }
                )
            if batch.revision != body.expected_revision:
                raise conflict(batch.revision)
            if body.item_id in active_samples(connection, identifier, now):
                raise conflict(batch.revision)
            recording = original.recording.view
            matching = tuple(
                item
                for item in store.active(connection, identifier)
                if item.item_id == body.item_id or str(item.recording_id) == recording.recording_id
            )
            if any(matches_policy(item, policy, binding) for item in matching):
                raise ProductError(
                    409, "VOICE_REUSE_ALREADY_LINKED", "这道题或这份录音已有复用关联，请先核对已确认样本。"
                )
            with_recording = open_recording(self.access.settings, original.recording)
            try:
                payload = os.pread(with_recording.descriptor, recording.byte_size, 0)
                if len(payload) != recording.byte_size:
                    raise unavailable_source()
                quality = assess_recording(payload, policy)
                with_recording.validate(original.recording)
            except OSError:
                raise unavailable_source() from None
            finally:
                with_recording.close()
            now = self.access.clock()
            self.require_voice(connection, scope, now)
            if self.reuse_approval(scope, now, batch.collection_plan_version_id) != approval:
                raise unavailable_reuse()
            self.originals.validated(connection, scope, original.sample_id, original.revision, now)
            self.originals.reader(connection, session, original, reuse_id)
            if self.samples.policies.require(connection, plan, now) != policy:
                raise ProductError(409, "VOICE_INPUT_CHANGED", "录音质量规则已变化，请重新核对复用资料。")
            sample = StoredReuse(
                reuse_id=reuse_id,
                source_sample_id=original.sample_id,
                source_revision=original.revision,
                collection_id=identifier,
                child_id=batch.child_id,
                recording_id=UUID(recording.recording_id),
                recording_revision=recording.revision,
                item_id=body.item_id,
                quality=quality,
                consent_id=batch.consent_id,
                recognition_consent_id=original.collection.consent_id,
                original_collection_id=original.collection.collection_id,
                policy_ref=policy.policy_ref,
                policy_version=policy.version,
                confirmed_by=UUID(actor),
                confirmed_at=now,
                approval_binding=binding,
            )
            confirmed = quality.status == "accepted"
            if confirmed and matching:
                connection.executemany(
                    "UPDATE product_voice_sample_reuses SET state='replaced',updated_at=? "
                    "WHERE collection_id=? AND child_id=? AND reuse_id=? AND state='active'",
                    ((now.timestamp(), str(identifier), str(batch.child_id), str(item.reuse_id)) for item in matching),
                )
            connection.execute(
                "INSERT INTO product_voice_sample_reuses (reuse_id,child_id,collection_id,item_id,source_sample_id,"
                "recording_id,state,snapshot_json,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    str(reuse_id),
                    str(batch.child_id),
                    str(identifier),
                    str(body.item_id),
                    str(original.sample_id),
                    recording.recording_id,
                    "active" if confirmed else "rejected",
                    sample.model_dump_json(),
                    now.timestamp(),
                ),
            )
            revision = self.bump(connection, batch, now) if confirmed else batch.revision
            audit(
                connection,
                actor,
                batch.child_id,
                "voice_sample_reuse",
                reuse_id,
                "voice.reuse_confirmed" if confirmed else "voice.reuse_quality_rejected",
                ("sourceSampleId", "itemId", "consentId", "quality"),
                revision,
                request_id,
                now,
            )
            response = ReuseOutcome(sample=sample, confirmed=confirmed, collection_revision=revision)
            self.remember(connection, actor, key, digest, sample, response.model_dump_json())
            return response

    def remove(
        self,
        session: ActiveSession,
        identifier: UUID,
        reuse_id: UUID,
        body: RemoveReuse,
        key: UUID,
        request_id: str,
    ) -> None:
        digest = hashlib.sha256(f"remove/{identifier}/{reuse_id}/{body.model_dump_json()}".encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            scope, batch = self.batch(connection, session, identifier, now)
            actor = scope.workspace.activity.actor_id
            if self.prior(connection, actor, key, digest, batch) is not None:
                return
            entry = store.find(connection, reuse_id)
            if entry is None or entry.collection_id != identifier or entry.child_id != batch.child_id:
                raise unavailable_source()
            if body.expected_revision != batch.revision:
                raise conflict(batch.revision)
            connection.execute(
                "UPDATE product_voice_sample_reuses SET state='removed',updated_at=? WHERE reuse_id=?",
                (now.timestamp(), str(reuse_id)),
            )
            revision = self.bump(connection, batch, now)
            audit(
                connection,
                actor,
                batch.child_id,
                "voice_sample_reuse",
                reuse_id,
                "voice.reuse_removed",
                ("state", "reason"),
                revision,
                request_id,
                now,
            )
            self.remember(connection, actor, key, digest, entry, body.model_dump_json())

    @staticmethod
    def bump(connection: sqlite3.Connection, batch: CollectionView, now: datetime) -> int:
        result = connection.execute(
            "UPDATE product_collections SET revision=revision+1,updated_at=? WHERE collection_id=? AND revision=?",
            (now.timestamp(), str(batch.collection_id), batch.revision),
        )
        if result.rowcount != 1:
            raise conflict(batch.revision)
        return batch.revision + 1

    @staticmethod
    def prior(connection: sqlite3.Connection, actor: str, key: UUID, digest: str, batch: CollectionView) -> str | None:
        store.require_operation(connection, actor, key)
        row = connection.execute(
            "SELECT request_digest,result_json,child_id,collection_id FROM product_voice_reuse_operations "
            "WHERE actor_id=? AND operation_id=?",
            (actor, str(key)),
        ).fetchone()
        if row is None:
            return None
        if (row[0], row[2], row[3]) != (digest, str(batch.child_id), str(batch.collection_id)):
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "这个操作编号已用于不同的复用请求。")
        return str(row[1])

    @staticmethod
    def remember(
        connection: sqlite3.Connection,
        actor: str,
        key: UUID,
        digest: str,
        sample: ReusedSample,
        result_json: str,
    ) -> None:
        connection.execute(
            "INSERT INTO product_voice_reuse_operations VALUES (?,?,?,?,?,?,?)",
            (
                actor,
                str(key),
                str(sample.child_id),
                str(sample.collection_id),
                str(sample.reuse_id),
                digest,
                result_json,
            ),
        )
