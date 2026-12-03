import hashlib
import sqlite3
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.catalog import AssessmentScales
from shenban.product.children.models import ConsentPurpose
from shenban.product.children.onboarding.service import require_key
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.recording_uploads import assessment
from shenban.product.recording_uploads.authority import denied, request_binding
from shenban.product.recording_uploads.codec import dimensions
from shenban.product.recording_uploads.formal_policy import formal_capture_approval
from shenban.product.recording_uploads.models import (
    AssessmentRecordingRef,
    CompleteUpload,
    JobAccepted,
    ReserveUpload,
    UploadBinding,
    UploadContext,
    UploadReservation,
)
from shenban.product.recording_uploads.policy import (
    bind_formal_capture,
    fixture_retention,
    permit,
    recheck_policy,
    retention,
    unavailable,
)
from shenban.product.recording_uploads.scanner import scanner_path
from shenban.product.recording_uploads.schema import transaction
from shenban.product.recordings.limits import STANDARD_DURATION_MS, duration_limit, pcm_size


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可用的录音上传")


def conflict() -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", "录音上传状态已变化，请重新读取")


def mismatch() -> ProductError:
    return ProductError(409, "IDEMPOTENCY_MISMATCH", "本次提交标识已用于不同的录音请求")


def key_digest(key: str | None) -> str:
    return hashlib.sha256(require_key(key).encode()).hexdigest()


def reserve_view(row: sqlite3.Row) -> UploadReservation:
    return UploadReservation(
        upload_id=row["upload_id"],
        upload_url=f"/api/v1/recordings/uploads/{row['upload_id']}/content",
        expires_at=datetime.fromtimestamp(row["expires_at"], UTC),
    )


def owned(
    connection: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    identifier: str,
    selected_org: str | None,
    scales: AssessmentScales | None = None,
) -> sqlite3.Row:
    row: sqlite3.Row | None = connection.execute(
        "SELECT * FROM recording_uploads WHERE upload_id = ? AND actor_id = ?", (identifier, session.identity.user_id)
    ).fetchone()
    if row is None:
        raise missing()
    saved = UploadBinding.model_validate_json(row["binding_json"])
    if saved.assessment is not None:
        assessment.require_upload(connection, access, session, saved, selected_org, scales=scales)
    elif request_binding(connection, access, session, saved.child_id, saved.purpose) != saved:
        raise denied()
    return row


def live(row: sqlite3.Row, now: datetime) -> None:
    if row["state"] == "expired" or now.timestamp() >= row["expires_at"]:
        raise ProductError(410, "RESOURCE_EXPIRED", "这次上传已经到期，请重新选择并提交录音")
    if row["state"] not in ("reserved", "uploaded"):
        raise conflict()


def policy_for_row(connection: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> ReserveUpload:
    body = ReserveUpload.model_validate_json(row["request_json"])
    scope = UploadBinding.model_validate_json(row["binding_json"])
    if (
        (row["actor_id"], row["child_id"]) != (scope.actor_id, scope.child_id)
        or (str(body.child_id), body.purpose) != (scope.child_id, scope.purpose)
        or body.assessment != (scope.assessment.reference if scope.assessment is not None else None)
    ):
        raise denied()
    recheck_policy(
        connection, row["upload_id"], row["permit_id"], scope, body, row["created_at"], row["retention_until"], now
    )
    return body


class UploadService:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.catalog = ContentCatalog(access.settings, access.clock)
        self.scales = AssessmentScales(access.settings)

    def capture_allowed(self, session: ActiveSession, child: str) -> bool:
        try:
            context = self.context(session, child, "service")
            return context.available and not context.fixture_only
        except ProductError:
            return False

    def context(self, session: ActiveSession, child: str, purpose: ConsentPurpose) -> UploadContext:
        with transaction(self.access.settings) as connection:
            return self.context_in(connection, session, child, purpose)

    def context_in(
        self, connection: sqlite3.Connection, session: ActiveSession, child: str, purpose: ConsentPurpose
    ) -> UploadContext:
        return self.upload_context(connection, request_binding(connection, self.access, session, child, purpose))

    def assessment_context(self, session: ActiveSession, reference: AssessmentRecordingRef) -> UploadContext:
        with transaction(self.access.settings) as connection:
            scope = assessment.reserve_binding(connection, self.access, session, reference, self.scales)
            return self.upload_context(connection, scope)

    def upload_context(self, connection: sqlite3.Connection, scope: UploadBinding) -> UploadContext:
        consent = next(item.consent_id for item in scope.consent_bindings if item.purpose == scope.purpose)
        is_assessment = scope.assessment is not None
        now = self.access.clock()
        has_permit = permit(connection, scope, now) is not None
        fixture_only = scope.data_origin == "synthetic" and not (has_permit or is_assessment)
        reason = None
        try:
            scanner_path()
            if scope.data_origin == "real":
                formal_capture_approval(scope, now)
            elif is_assessment and not has_permit:
                raise unavailable()
            if fixture_only:
                fixture_retention()
        except ProductError as error:
            reason = error.message
        maximum = STANDARD_DURATION_MS if fixture_only else duration_limit(scope.purpose, assessment=is_assessment)
        return UploadContext(
            child_id=scope.child_id,
            purpose=scope.purpose,
            consent_id=consent,
            available=reason is None,
            fixture_only=fixture_only,
            reason=reason,
            max_duration_ms=maximum,
            max_bytes=pcm_size(maximum),
        )

    def reserve(
        self, session: ActiveSession, body: ReserveUpload, key: str | None, selected_org: str | None = None
    ) -> UploadReservation:
        operation = key_digest(key)
        dimensions(body)
        with transaction(self.access.settings, write=True) as connection:
            if body.assessment is None:
                scope = request_binding(connection, self.access, session, str(body.child_id), body.purpose)
            else:
                if selected_org is not None and selected_org != str(body.assessment.org_id):
                    raise denied()
                scope = assessment.reserve_binding(
                    connection, self.access, session, body.assessment, self.scales, body.child_id
                )
            if not any(
                item.purpose == body.purpose and item.consent_id == str(body.consent_id)
                for item in scope.consent_bindings
            ):
                raise denied()
            now = self.access.clock()
            previous = connection.execute(
                "SELECT * FROM recording_uploads WHERE actor_id = ? AND creation_key = ?", (scope.actor_id, operation)
            ).fetchone()
            if previous is not None:
                if body != ReserveUpload.model_validate_json(previous["request_json"]):
                    raise mismatch()
                row = owned(connection, self.access, session, previous["upload_id"], selected_org, self.scales)
                if (body.assessment is not None or scope.data_origin == "real") and row["state"] in (
                    "reserved",
                    "uploaded",
                ):
                    live(row, now)
                    policy_for_row(connection, row, now)
            if body.practice is not None:
                from shenban.product.training_practice.recordings import authorize_practice_recording

                authorize_practice_recording(
                    connection,
                    self.access,
                    session,
                    body.child_id,
                    body.practice,
                    self.catalog,
                    new_upload=previous is None,
                    duration_ms=body.expected_duration_ms,
                )
            if previous is not None:
                return reserve_view(previous)
            scanner_path()
            window = retention(connection, scope, body, now)
            quota = connection.execute(
                "SELECT count(*) FROM recording_uploads WHERE actor_id = ? "
                "AND state IN ('reserved','uploaded','queued') AND expires_at > ?",
                (scope.actor_id, now.timestamp()),
            )
            if quota.fetchone()[0] >= 8:
                raise ProductError(429, "RATE_LIMITED", "请先完成或取消已有录音上传", retry_after=30)
            retained_count = connection.execute(
                "SELECT count(*),count(*) FILTER (WHERE actor_id=?) FROM recording_uploads "
                "WHERE retention_until>? AND state IN ('reserved','uploaded','queued','ready')",
                (scope.actor_id, now.timestamp()),
            ).fetchone()
            if retained_count[0] >= 256 or retained_count[1] >= 64:
                raise ProductError(429, "RATE_LIMITED", "录音存储额度已满，请稍后再试", retry_after=60)
            identifier = str(uuid4())
            expires = min(now + timedelta(minutes=10), window.valid_until, window.retention_until, session.expires_at)
            connection.execute(
                "INSERT INTO recording_uploads VALUES (?,?,?,?,?,?,?,'reserved',?,?,?)",
                (
                    identifier,
                    scope.actor_id,
                    scope.child_id,
                    operation,
                    body.model_dump_json(exclude={"assessment"} if body.assessment is None else None),
                    scope.model_dump_json(exclude={"assessment"} if scope.assessment is None else None),
                    window.permit_id,
                    expires.timestamp(),
                    window.retention_until.timestamp(),
                    now.timestamp(),
                ),
            )
            if window.approval is not None:
                bind_formal_capture(connection, identifier, window.approval)
            return UploadReservation(
                upload_id=identifier, upload_url=f"/api/v1/recordings/uploads/{identifier}/content", expires_at=expires
            )

    def expected(self, session: ActiveSession, identifier: str, selected_org: str | None = None) -> int:
        with transaction(self.access.settings) as connection:
            row = owned(connection, self.access, session, identifier, selected_org, self.scales)
            now = self.access.clock()
            live(row, now)
            return policy_for_row(connection, row, now).byte_size

    def put(self, session: ActiveSession, identifier: str, payload: bytes, selected_org: str | None = None) -> None:
        fingerprint = hashlib.sha256(payload).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            row = owned(connection, self.access, session, identifier, selected_org, self.scales)
            now = self.access.clock()
            live(row, now)
            body = policy_for_row(connection, row, now)
            if len(payload) != body.byte_size or fingerprint != body.sha256:
                raise ProductError(422, "CHECKSUM_MISMATCH", "录音内容与预留大小或摘要不一致，请重新选择")
            if row["state"] == "reserved":
                connection.execute("INSERT INTO recording_upload_objects VALUES (?,?)", (identifier, payload))
                connection.execute("UPDATE recording_uploads SET state='uploaded' WHERE upload_id=?", (identifier,))

    def complete(
        self,
        session: ActiveSession,
        identifier: str,
        body: CompleteUpload,
        key: str | None,
        selected_org: str | None = None,
    ) -> JobAccepted:
        operation = key_digest(key)
        with transaction(self.access.settings, write=True) as connection:
            row = owned(connection, self.access, session, identifier, selected_org)
            now = self.access.clock()
            request = ReserveUpload.model_validate_json(row["request_json"])
            previous = connection.execute(
                "SELECT j.upload_id,j.job_id FROM recording_complete_keys k JOIN "
                "recording_processing_jobs j ON j.job_id=k.job_id WHERE k.actor_id=? AND k.operation_key=?",
                (row["actor_id"], operation),
            ).fetchone()
            if previous is not None:
                if previous["upload_id"] != identifier or body.sha256 != request.sha256:
                    raise mismatch()
                return JobAccepted(job_id=previous["job_id"])
            if request.sha256 != body.sha256:
                raise ProductError(422, "CHECKSUM_MISMATCH", "完成提交的摘要与本次预留不一致")
            job = connection.execute(
                "SELECT job_id FROM recording_processing_jobs WHERE upload_id=?", (identifier,)
            ).fetchone()
            if job is None:
                if request.assessment is not None:
                    owned(connection, self.access, session, identifier, selected_org, self.scales)
                live(row, now)
                if row["state"] != "uploaded":
                    raise conflict()
                policy_for_row(connection, row, now)
                job_id, recording_id = str(uuid4()), str(uuid4())
                connection.execute(
                    "INSERT INTO recording_processing_jobs VALUES (?,?,?,'queued',NULL,NULL,NULL,1,?,?)",
                    (job_id, identifier, recording_id, now.timestamp(), now.timestamp()),
                )
                connection.execute("INSERT INTO recording_publish_intents VALUES (?)", (recording_id,))
                connection.execute("UPDATE recording_uploads SET state='queued' WHERE upload_id=?", (identifier,))
            else:
                job_id = str(job[0])
            connection.execute(
                "INSERT INTO recording_complete_keys VALUES (?,?,?)", (row["actor_id"], operation, job_id)
            )
            return JobAccepted(job_id=job_id)

    def cancel(self, session: ActiveSession, identifier: str, selected_org: str | None = None) -> None:
        with transaction(self.access.settings, write=True) as connection:
            row = owned(connection, self.access, session, identifier, selected_org)
            if row["state"] in ("cancelled", "expired", "failed"):
                return
            if row["state"] == "ready":
                raise conflict()
            connection.execute("DELETE FROM recording_upload_objects WHERE upload_id=?", (identifier,))
            connection.execute("UPDATE recording_uploads SET state='cancelled' WHERE upload_id=?", (identifier,))
            connection.execute(
                "UPDATE recording_processing_jobs SET status='cancelled',revision=revision+1, "
                "updated_at=?,lease_id=NULL,lease_until=NULL WHERE upload_id=? AND status IN ('queued','running')",
                (self.access.clock().timestamp(), identifier),
            )
