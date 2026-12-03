import sqlite3
from datetime import UTC, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from shenban.product.access import ProductAccess
from shenban.product.analysis.material import CourseMaterial, course_material, item_label_and_audio, reference_url
from shenban.product.analysis.models import AnalysisExample
from shenban.product.child_workspace.access import ChildActivity
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.overview.models import MetricPeriod
from shenban.product.recording_uploads.models import PracticeRecordingRef, ReserveUpload
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.recordings.files import open_recording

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

    def original_url(
        self, conn: sqlite3.Connection, session: ActiveSession, child_id: str, row: sqlite3.Row
    ) -> str | None:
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
            if str(request.consent_id) not in record.view.consent_ids:
                return None
            open_recording(self.media.settings, record).close()
        except ProductError as error:
            if error.status not in (403, 404, 410):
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
            original = self.original_url(conn, session, child.child_id, row)
            if original is None:
                continue
            version_id = UUID(row["content_version_id"])
            if version_id not in versions:
                versions[version_id] = course_material(conn, self.catalog, session, child.data_origin, version_id)
            course = versions[version_id]
            if course is None:
                continue
            item_id = UUID(row["item_id"])
            item = item_label_and_audio(course.snapshot, item_id)
            if item is None:
                continue
            label, audio = item
            examples.append(
                AnalysisExample(
                    attempt_id=row["attempt_id"],
                    item_id=item_id,
                    content_version_id=version_id,
                    item_label=label,
                    submitted_at=datetime.fromtimestamp(row["created_at"], UTC),
                    original_audio_url=original,
                    reference_audio_url=reference_url(self.catalog, course, audio),
                )
            )
        return tuple(examples)
