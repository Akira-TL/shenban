import sqlite3
from datetime import UTC, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from shenban.product.access import ProductAccess
from shenban.product.analysis.material import CourseMaterial, course_material, example_material, reference_url
from shenban.product.analysis.models import AnalysisExample
from shenban.product.child_workspace.access import ChildActivity
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.overview.models import MetricPeriod
from shenban.product.recording_uploads.models import PracticeRecordingRef, ReserveUpload
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.models import RecordingRecord

ATTEMPT_RECORDINGS = """
SELECT a.attempt_id, a.training_session_id, a.item_id, a.created_at, a.recording_id,
       s.content_version_id, u.request_json
FROM product_training_sessions s
JOIN product_training_attempts a USING(training_session_id)
JOIN product_recordings r ON r.recording_id=a.recording_id AND r.child_id=s.child_id AND r.actor_id=s.actor_id
JOIN recording_processing_jobs j ON j.recording_id=r.recording_id AND j.status='succeeded'
JOIN recording_uploads u ON u.upload_id=j.upload_id AND u.child_id=s.child_id AND u.actor_id=s.actor_id
WHERE s.child_id=? AND s.status<>'cancelled' AND a.status IN ('valid','unscored')
  AND u.state='ready' AND r.fixture_provenance IS NULL
  AND a.created_at>=? AND a.created_at<? AND a.created_at<=?
ORDER BY a.created_at DESC, a.attempt_id DESC
"""


class PracticeExamples:
    def __init__(self, access: ProductAccess) -> None:
        self.catalog = ContentCatalog(access.settings, access.clock)
        self.media = RecordingMediaAccess(access)

    def authorized_recording(
        self, conn: sqlite3.Connection, session: ActiveSession, child_id: str, row: sqlite3.Row
    ) -> RecordingRecord | None:
        try:
            request = ReserveUpload.model_validate_json(row["request_json"])
            expected = PracticeRecordingRef(
                training_session_id=row["training_session_id"], item_id=row["item_id"], attempt_id=row["attempt_id"]
            )
        except ValidationError:
            return None
        if request.practice != expected or str(request.child_id) != child_id or request.purpose != "service":
            return None
        try:
            record = self.media.authorize_in(conn, session, row["recording_id"], "service", None).record
        except ProductError as error:
            if error.status not in (403, 404, 410):
                raise
            return None
        return record if str(request.consent_id) in record.view.consent_ids else None

    def original_url(self, record: RecordingRecord) -> str | None:
        try:
            open_recording(self.media.settings, record).close()
        except ProductError as error:
            if error.status != 404:
                raise
            return None
        return record.view.media_path

    def read(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        child: ChildActivity,
        period: MetricPeriod,
        now: datetime,
    ) -> tuple[AnalysisExample, ...]:
        zone = ZoneInfo(period.timezone)
        last_day = min(period.end, now.astimezone(zone).date())
        if last_day < period.start:
            return ()
        first = datetime.combine(period.start, time.min, zone).timestamp()
        until = datetime.combine(last_day + timedelta(days=1), time.min, zone).timestamp()
        rows = conn.execute(ATTEMPT_RECORDINGS, (child.child_id, first, until, now.timestamp()))
        versions: dict[UUID, CourseMaterial | None] = {}
        examples: list[AnalysisExample] = []
        for row in rows:
            record = self.authorized_recording(conn, session, child.child_id, row)
            if record is None:
                continue
            version_id = UUID(row["content_version_id"])
            if version_id not in versions:
                versions[version_id] = course_material(conn, self.catalog, session, child.data_origin, version_id)
            course = versions[version_id]
            if course is None:
                continue
            item_id = UUID(row["item_id"])
            item = example_material(course, item_id)
            if item is None:
                continue
            original = self.original_url(record)
            reference = reference_url(self.catalog, course, item.audio_asset_id)
            synthetic = item.synthetic_reference_text if original is None else None
            if original is None and reference is None and synthetic is None:
                continue
            examples.append(
                AnalysisExample(
                    attempt_id=row["attempt_id"],
                    item_id=item_id,
                    content_version_id=version_id,
                    item_label=item.label,
                    submitted_at=datetime.fromtimestamp(row["created_at"], UTC),
                    original_audio_url=original,
                    reference_audio_url=reference,
                    synthetic_reference_text=synthetic,
                )
            )
        return tuple(examples)
