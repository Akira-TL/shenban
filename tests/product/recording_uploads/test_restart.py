import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from threading import Event
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.database import ProductSettings, connect
from shenban.product.recording_uploads import worker
from shenban.product.recording_uploads.models import RecordingJob
from shenban.product.responses import ApiReply
from tests.product.support import NoSpeech

from .support import UploadCase


class RestartTests(UploadCase):
    def test_reclaimed_publication_retains_its_file_after_an_earlier_transaction_fails(self) -> None:
        self.approve()
        body = self.request(self.payload)
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        key = str(uuid4())
        rolled_back, release = Event(), Event()
        actual_transaction = worker.transaction

        with connect(self.settings) as connection:
            connection.execute(
                "CREATE TRIGGER interrupt_publication_test BEFORE INSERT ON product_recordings "
                "BEGIN SELECT RAISE(ABORT,'planned publication interruption'); END"
            )

        @contextmanager
        def controlled_transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
            try:
                with actual_transaction(settings, write=write) as connection:
                    yield connection
            except sqlite3.IntegrityError as error:
                if str(error) == "planned publication interruption":
                    rolled_back.set()
                    release.wait(8)
                raise

        with patch.object(worker, "transaction", controlled_transaction), ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(self.complete, upload, body, key)
            try:
                self.assertTrue(rolled_back.wait(5))
                with connect(self.settings) as connection:
                    connection.execute("DROP TRIGGER interrupt_publication_test")
                self.now += timedelta(seconds=65)
                recovered_id = self.complete(upload, body, key)
                recovered = self.job(recovered_id)
                self.assertEqual(recovered.status, "succeeded", recovered.error_code)
                self.assertIsNotNone(recovered.result_ref)
                media = f"/api/v1/recordings/{recovered.result_ref}/media?purpose=service"
                self.assertEqual(self.device.get(media).status_code, 200)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=10), recovered_id)

        response = self.device.get(media)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.content), len(self.payload))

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
