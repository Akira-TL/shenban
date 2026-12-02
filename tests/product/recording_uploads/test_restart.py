from dataclasses import replace
from datetime import timedelta
from threading import Event
from time import monotonic

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.database import connect
from shenban.product.recording_uploads.models import RecordingJob
from shenban.product.responses import ApiReply
from tests.product.support import NoSpeech

from .support import UploadCase


class RestartTests(UploadCase):
    def test_new_application_recovers_inflight_sqlite_snapshot_without_storing_session_cookie(self) -> None:
        body = self.request(self.payload)
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        root = self.root / "recovery"
        root.mkdir(mode=0o700)
        settings = replace(self.settings, database_path=root / "restored.sqlite3")
        observed: list[str] = []

        def snapshot() -> None:
            with connect(self.settings) as source, connect(settings) as saved:
                source.backup(saved)
                row = saved.execute(
                    "SELECT j.status,u.binding_json FROM recording_processing_jobs j "
                    "JOIN recording_uploads u USING(upload_id) WHERE u.upload_id=?",
                    (upload.upload_id,),
                ).fetchone()
                observed.append(str(row[0]))
                cookie = self.device.cookies.get(self.settings.cookie_name)
                assert cookie is not None and cookie not in str(row[1])

        self.peer.after_receive = snapshot
        original = self.job(self.complete(upload, body))
        self.assertEqual(observed, ["running"])
        self.assertEqual(original.status, "succeeded")
        self.peer.after_receive = None
        self.now += timedelta(seconds=65)
        with TestClient(
            create_app(
                SpeechService(NoSpeech(), root / "audio"), product_settings=settings, product_clock=lambda: self.now
            ),
            base_url="https://testserver",
        ) as restored:
            restored.cookies.update(self.device.cookies)
            deadline = monotonic() + 10
            while True:
                response = restored.get(f"/api/v1/jobs/{original.job_id}")
                self.assertEqual(response.status_code, 200, response.text)
                result = ApiReply[RecordingJob].model_validate_json(response.content).data
                if result.status not in ("running", "queued") or monotonic() >= deadline:
                    break
                Event().wait(0.02)
            self.assertEqual((result.status, result.result_ref), ("succeeded", original.result_ref))
            self.assertEqual(
                restored.get(f"/api/v1/recordings/{result.result_ref}/media?purpose=service").content, self.payload
            )
        self.assertEqual(self.peer.seen, [self.payload, self.payload])
        with connect(settings) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM product_recordings").fetchone(), (1,))
            self.assertEqual(connection.execute("SELECT count(*) FROM recording_upload_objects").fetchone(), (0,))
