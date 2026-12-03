import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.children.age import age_in_timezone
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.contents.models import PracticeItem, SyllableDemo
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.pronunciation.models import AttemptRef, InputRef, Reason, Target
from shenban.product.recording_uploads.models import PracticeRecordingRef, ReserveUpload
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.models import RecordingRecord
from shenban.product.training_practice.access import approved_material, require_practice_child
from shenban.product.training_practice.attempts import ATTEMPTS, attempt_view
from shenban.product.training_practice.models import TrainingAttempt
from shenban.product.training_practice.store import stored_session


@dataclass(frozen=True)
class Source:
    ref: AttemptRef
    attempt: TrainingAttempt
    recording: RecordingRecord | None
    target: InputRef | None
    age_years: int | None
    reason: Reason | None
    child_session: bool
    syllable_demos: tuple[SyllableDemo, ...] = ()

    def demo_asset(self, target: Target) -> UUID | None:
        return next(
            (
                demo.asset_id
                for demo in self.syllable_demos
                if (demo.target_id, demo.asset_id) == (target.target_id, target.syllable_demo_asset_id)
            ),
            None,
        )


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "发音评估来源暂时无法核验", retryable=True)


def denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "当前会话没有发音评估访问权限")


def initial_reason(attempt: TrainingAttempt) -> Reason | None:
    if attempt.status == "skipped":
        return "SKIPPED"
    if "NO_AUDIO" in attempt.reasons or "SILENT_RECORDING" in attempt.reasons:
        return "NO_AUDIO"
    if attempt.failed_recording_job_id is not None or "RECORDING_PROCESSING_FAILED" in attempt.reasons:
        return "RECORDING_PROCESSING_FAILED"
    if "RECORDING_UNAVAILABLE" in attempt.reasons:
        return "RECORDING_UNAVAILABLE"
    return "NO_RECORDING" if attempt.recording_id is None else None


class PracticeSource:
    def __init__(self, access: ProductAccess, catalog: ContentCatalog, media: RecordingMediaAccess) -> None:
        self.access, self.catalog, self.media = access, catalog, media

    def read(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        training_id: UUID,
        attempt_id: UUID,
        now: datetime,
        *,
        write: bool = False,
    ) -> Source:
        training = stored_session(conn, training_id)
        identity = self.access.identities.current_identity(conn, session, now)
        child_session = Role.CHILD in identity.roles
        if write and not child_session:
            raise denied()
        child_id = training["child_id"]
        authority = (
            require_practice_child(conn, self.access, session, child_id, now)
            if child_session
            else guardian_authority(conn, self.access.settings, identity, child_id, identity.user_id, now)
        )
        require_open(conn, child_id)
        row = conn.execute(
            ATTEMPTS + " WHERE a.attempt_id=? AND a.training_session_id=?",
            (now.timestamp(), str(attempt_id), str(training_id)),
        ).fetchone()
        if row is None or training["status"] == "cancelled":
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前范围内的发音练习记录")
        attempt = attempt_view(row)
        ref = AttemptRef(
            training_session_id=training_id,
            attempt_id=attempt_id,
            content_version_id=attempt.content_version_id,
            item_id=attempt.item_id,
        )
        reason = initial_reason(attempt)
        recording = None
        if reason is None and attempt.recording_id is not None:
            try:
                recording = self.recording(conn, session, attempt)
            except ProductError as error:
                if error.status not in (403, 404, 410):
                    raise
                reason = "RECORDING_UNAVAILABLE"
        if recording is None:
            return Source(ref, attempt, None, None, None, reason, child_session)
        try:
            material = approved_material(
                self.catalog,
                conn,
                session,
                authority.activity,
                attempt.content_version_id,
                now,
            )
        except ProductError as error:
            if error.status not in (404, 410, 422, 503):
                raise
            return Source(ref, attempt, recording, None, None, "MATERIAL_UNAVAILABLE", child_session)
        item = next((entry for entry in material.items if entry.item_id == attempt.item_id), None)
        if (
            material.version_id != attempt.content_version_id
            or not isinstance(item, PracticeItem)
            or item.kind not in ("phoneme", "word")
        ):
            return Source(ref, attempt, recording, None, None, "MATERIAL_UNAVAILABLE", child_session)
        if authority.activity.data_origin != "real" or recording.view.fixture_provenance is not None:
            return Source(ref, attempt, recording, None, None, "POLICY_UNAVAILABLE", child_session)
        child = conn.execute(
            "SELECT birth_date,age_years FROM product_children WHERE child_id=?", (child_id,)
        ).fetchone()
        if child is None:
            raise denied()
        age = age_in_timezone(date.fromisoformat(child[0]), now, authority.activity.timezone) if child[0] else child[1]
        target = InputRef(
            **ref.model_dump(),
            recording_id=recording.view.recording_id,
            recording_revision=recording.view.revision,
            recording_sha256=recording.view.sha256,
            duration_ms=recording.view.duration_ms,
            kind=item.kind,
        )
        return Source(ref, attempt, recording, target, age, None, child_session, item.syllable_demos)

    def recording(self, conn: sqlite3.Connection, session: ActiveSession, attempt: TrainingAttempt) -> RecordingRecord:
        if attempt.recording_id is None:
            raise denied()
        identifier = str(attempt.recording_id)
        evidence = conn.execute(
            "SELECT u.request_json FROM recording_uploads u JOIN recording_processing_jobs j USING(upload_id) "
            "WHERE j.recording_id=? AND j.status='succeeded' AND u.state='ready' AND u.child_id=?",
            (identifier, str(attempt.child_id)),
        ).fetchone()
        expected = PracticeRecordingRef(
            training_session_id=attempt.training_session_id,
            item_id=attempt.item_id,
            attempt_id=attempt.attempt_id,
        )
        if evidence is None or ReserveUpload.model_validate_json(evidence[0]).practice != expected:
            raise denied()
        if (
            conn.execute(
                "SELECT 1 FROM product_data_deletion_recordings WHERE recording_id=?",
                (identifier,),
            ).fetchone()
            is not None
        ):
            raise denied()
        record = self.media.authorize_in(conn, session, identifier, "service", None).record
        if record.view.child_id != str(attempt.child_id):
            raise denied()
        open_recording(self.access.settings, record).close()
        return record
