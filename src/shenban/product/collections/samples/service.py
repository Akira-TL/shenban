import hashlib
import sqlite3
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.collections.authority import CollectionScope, purpose_for
from shenban.product.collections.models import CollectionView
from shenban.product.collections.plans.catalog import CollectionPlanCatalog
from shenban.product.collections.plans.models import CollectionPlanVersion
from shenban.product.collections.sample_quality.policy import QualityPolicyStore
from shenban.product.collections.sample_quality.schema import begin_publication
from shenban.product.collections.samples import repository
from shenban.product.collections.samples.authority import attached_source, authorized_collection, inactive, missing
from shenban.product.collections.samples.links import active_samples
from shenban.product.collections.samples.models import CaptureContext, QualityJob, SampleAccepted, SubmitSample
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.identity.models import ActiveSession
from shenban.product.recording_uploads.authority import request_binding
from shenban.product.recording_uploads.service import UploadService
from shenban.product.recordings.files import open_recording

QUALITY_DEADLINE = timedelta(minutes=3)


def mismatch() -> ProductError:
    return ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于其他样本或不同的提交内容。")


def item_must_be_in_plan(plan: CollectionPlanVersion, item_id: UUID) -> None:
    if not any(item.item_id == item_id for item in plan.items):
        raise ProductError(422, "VALIDATION_FAILED", "这道题不在本次采集计划的固定版本中。")


class Samples:
    def __init__(self, access: ProductAccess, plans: CollectionPlanCatalog, uploads: UploadService) -> None:
        self.access = access
        self.plans = plans
        self.uploads = uploads
        self.policies = QualityPolicyStore(access.settings)
        with connect(access.settings) as connection:
            connection.executescript(repository.SCHEMA)
            begin_publication(connection)

    def allowed_plan(
        self, connection: sqlite3.Connection, session: ActiveSession, scope: CollectionScope, collection: CollectionView
    ) -> CollectionPlanVersion:
        if collection.status != "draft":
            raise inactive()
        return self.plans.require(
            session,
            collection.collection_plan_version_id,
            collection.kind,
            scope.workspace.activity.data_origin,
            scope.age_years,
            connection=connection,
        )

    def capture_reason(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        collection: CollectionView,
        plan: CollectionPlanVersion,
        now: datetime,
    ) -> str | None:
        try:
            policy = self.policies.require(connection, plan, now)
            context = self.uploads.context_in(
                connection, session, str(collection.child_id), purpose_for(collection.kind)
            )
        except ProductError as error:
            if error.status in (409, 410, 503):
                return error.message
            raise
        if not context.available:
            return context.reason or "录音服务当前不可用。"
        if context.fixture_only:
            return "当前没有此用途的麦克风采集许可。"
        if context.sample_rate != policy.sample_rate:
            return "当前录音服务与获准质量规则的采样率不一致。"
        return None

    def capture(self, session: ActiveSession, identifier: UUID) -> CaptureContext:
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            scope, collection = authorized_collection(connection, self.access, session, identifier, now)
            plan = self.allowed_plan(connection, session, scope, collection)
            reason = self.capture_reason(connection, session, collection, plan, now)
            return CaptureContext(
                collection=collection,
                plan=plan,
                recording_available=reason is None,
                unavailable_reason=reason,
                samples=repository.collection_samples(connection, identifier, now),
            )

    def submit(
        self, session: ActiveSession, identifier: UUID, body: SubmitSample, key: UUID, request_id: str
    ) -> SampleAccepted:
        digest = hashlib.sha256(f"{identifier}/{body.model_dump_json()}".encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            scope, collection = authorized_collection(connection, self.access, session, identifier, now)
            plan = self.allowed_plan(connection, session, scope, collection)
            policy = self.policies.require(connection, plan, now)
            item_must_be_in_plan(plan, body.item_id)
            authority = request_binding(
                connection, self.access, session, str(collection.child_id), purpose_for(collection.kind)
            )
            actor = authority.actor_id
            if connection.execute(
                "SELECT 1 FROM product_data_deletion_samples WHERE collection_id=? AND attempt_id=?",
                (str(identifier), str(body.attempt_id)),
            ).fetchone():
                raise missing()
            if repository.removal_operation(connection, actor, key) is not None:
                raise mismatch()
            previous = repository.operation(connection, actor, key)
            if previous is not None:
                if previous.action != "submit" or previous.digest != digest:
                    raise mismatch()
                row = repository.sample_row(connection, previous.sample_id)
                if row is None or row["collection_id"] != str(identifier):
                    raise missing()
                return SampleAccepted(sample_id=previous.sample_id, quality_job_id=UUID(row["quality_job_id"]))
            existing = connection.execute(
                "SELECT s.sample_id,quality_job_id,item_id,recording_id,created_by,removed.sample_id "
                "FROM product_collection_samples s "
                "LEFT JOIN product_collection_sample_removals removed USING(sample_id) "
                "WHERE collection_id=? AND attempt_id=? AND NOT EXISTS ("
                "SELECT 1 FROM product_data_deletion_recordings d WHERE d.recording_id=s.recording_id)",
                (str(identifier), str(body.attempt_id)),
            ).fetchone()
            if existing is not None:
                if existing[2:5] != (str(body.item_id), str(body.recording_id), actor):
                    raise mismatch()
                if existing[5] is not None:
                    raise missing()
                accepted = SampleAccepted(sample_id=UUID(existing[0]), quality_job_id=UUID(existing[1]))
            else:
                ready = attached_source(connection, authority, body.recording_id, now)
                if ready.view.sample_rate != policy.sample_rate:
                    raise ProductError(422, "QUALITY_INPUT_UNAVAILABLE", "录音的采样率与获准规则不一致。")
                open_recording(self.access.settings, ready).close()
                used = connection.execute(
                    "SELECT 1 FROM product_collection_samples WHERE collection_id=? AND recording_id=?",
                    (str(identifier), str(body.recording_id)),
                ).fetchone()
                if used is not None:
                    raise ProductError(409, "RECORDING_IN_USE", "这段录音已提交到该采集批次，请为本次重录提交新录音。")
                accepted = SampleAccepted(sample_id=uuid4(), quality_job_id=uuid4())
                connection.execute(
                    "INSERT INTO product_collection_samples "
                    "(sample_id,quality_job_id,collection_id,child_id,item_id,attempt_id,"
                    "recording_id,recording_revision,"
                    "created_by,purpose,authority_json,status,revision,deadline,created_at,updated_at,request_id) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,'queued',1,?,?,?,?)",
                    (
                        str(accepted.sample_id),
                        str(accepted.quality_job_id),
                        str(identifier),
                        str(collection.child_id),
                        str(body.item_id),
                        str(body.attempt_id),
                        str(body.recording_id),
                        ready.view.revision,
                        actor,
                        authority.purpose,
                        authority.model_dump_json(),
                        (now + QUALITY_DEADLINE).timestamp(),
                        now.timestamp(),
                        now.timestamp(),
                        request_id,
                    ),
                )
                current = repository.sample_row(connection, accepted.sample_id)
                if current is None:
                    raise missing()
                repository.audit(connection, repository.view(current), actor, "submitted", request_id)
            repository.remember(
                connection, actor, key, repository.Operation("submit", digest, accepted.sample_id, None)
            )
            return accepted

    def job(self, session: ActiveSession, identifier: UUID) -> QualityJob | None:
        with transaction(self.access.settings) as connection:
            row = repository.sample_row(connection, identifier, job=True)
            if row is None:
                return None
            now = self.access.clock()
            _, collection = authorized_collection(connection, self.access, session, UUID(row["collection_id"]), now)
            if collection.status != "draft":
                raise missing()
            confirmed = active_samples(connection, collection.collection_id, now).get(UUID(row["item_id"]))
            return repository.job_view(row, confirmed=confirmed == UUID(row["sample_id"]))
