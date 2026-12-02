from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import uuid4

from shenban.product.access import ProductAccess
from shenban.product.recording_uploads.lifecycle import clean
from shenban.product.recordings.files import storage_root
from shenban.product.recordings.models import RecordingView
from shenban.product.responses import ApiReply

from .support import UploadCase


class LifecycleTests(UploadCase):
    def test_bound_child_approved_nonfixture_audio_round_trip_and_retention(self) -> None:
        self.enter_child()
        ordinary = self.device.get("/api/v1/session/child")
        self.assertEqual(ordinary.status_code, 200)
        self.assertNotIn("expression.audio", ordinary.json()["data"]["capabilities"])
        self.approve()
        authorized = self.device.get("/api/v1/session/child")
        self.assertEqual(authorized.status_code, 200)
        self.assertIn("expression.audio", authorized.json()["data"]["capabilities"])
        payload = self.payload[:44] + b"\x03\x00" * ((len(self.payload) - 44) // 2)
        body = self.request(payload)
        self.assertFalse(self.context_for("service").fixture_only)
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, payload).status_code, 204)
        self.assertEqual(self.count("product_recordings"), 0)
        job = self.job(self.complete(upload, body))
        self.assertEqual((job.status, job.kind, job.progress), ("succeeded", "recording_processing", None))
        self.assertIsNotNone(job.result_ref)
        self.assertEqual(self.peer.seen, [payload])
        result = self.device.get(f"/api/v1/recordings/{job.result_ref}")
        self.assertEqual(result.status_code, 200, result.text)
        view = ApiReply[RecordingView].model_validate_json(result.content).data
        self.assertEqual(
            (view.child_id, view.created_by, view.consent_ids), (self.child, self.actor, (str(body.consent_id),))
        )
        self.assertEqual((view.duration_ms, view.sha256, view.byte_size), (100, body.sha256, len(payload)))
        self.assertIsNone(view.fixture_provenance)
        self.assertEqual(view.retention_until, self.now + timedelta(minutes=7))
        stream = self.device.get(view.media_path, headers={"Range": "bytes=40-53"})
        self.assertEqual(stream.status_code, 206)
        self.assertEqual(stream.content, payload[40:54])
        self.assertNotIn("storageKey", result.text)
        self.assertEqual(self.count("recording_upload_objects"), 0)
        path = storage_root(self.settings) / f"{job.result_ref}.wav"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.now = view.retention_until
        expired = self.device.get("/api/v1/session/child")
        self.assertEqual(expired.status_code, 200)
        self.assertNotIn("expression.audio", expired.json()["data"]["capabilities"])
        self.assertIn("expression.text", expired.json()["data"]["capabilities"])
        self.assertNotEqual(self.device.get(view.media_path).status_code, 200)
        clean(ProductAccess(self.settings, lambda: self.now))
        self.assertFalse(path.exists())
        self.assertEqual(self.count("product_recordings"), 1)

    def test_duplicate_keys_and_concurrent_confirmation_publish_exactly_one_recording(self) -> None:
        key = str(uuid4())
        body = self.request(self.payload)
        upload = self.reserve(body, key)
        self.assertEqual(self.reserve(body, key), upload)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        with ThreadPoolExecutor(max_workers=3) as executor:
            jobs = list(executor.map(lambda k: self.complete(upload, body, k), (key, key, str(uuid4()))))
        self.assertEqual(len(set(jobs)), 1)
        self.assertEqual(self.job(jobs[0]).status, "succeeded")
        self.assertEqual(self.count("product_recordings"), 1)
        self.assertEqual(self.count("recording_processing_jobs"), 1)
        self.assertEqual(self.peer.seen, [self.payload])
        wrong = self.device.post(
            f"/api/v1/recordings/uploads/{upload.upload_id}/complete",
            json={"sha256": "1" * 64},
            headers=self.headers(key),
        )
        self.assertEqual(wrong.status_code, 409)

    def test_cancel_while_scan_in_flight_is_terminal_and_cannot_publish(self) -> None:
        started, release = Event(), Event()

        def scanning() -> None:
            started.set()
            if not release.wait(8):
                raise RuntimeError("受控扫描未得到测试释放")

        self.peer.after_receive = scanning
        body = self.request(self.payload)
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        with ThreadPoolExecutor(max_workers=1) as executor:
            completing = executor.submit(self.complete, upload, body)
            try:
                self.assertTrue(started.wait(8))
                cancel = self.device.delete(f"/api/v1/recordings/uploads/{upload.upload_id}", headers=self.headers())
                self.assertEqual(cancel.status_code, 204, cancel.text)
            finally:
                release.set()
            job = self.job(completing.result())
        self.assertEqual((job.status, job.result_ref), ("cancelled", None))
        self.assertEqual(self.count("product_recordings"), 0)
        self.assertEqual(self.count("recording_upload_objects"), 0)

    def test_expired_reservation_drops_staged_object_and_late_put_cannot_restore_it(self) -> None:
        body = self.request(self.payload)
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        self.now = upload.expires_at
        self.assertEqual(self.put(upload, self.payload).status_code, 410)
        clean(ProductAccess(self.settings, lambda: self.now))
        self.assertEqual(self.count("recording_upload_objects"), 0)
        self.assertEqual(self.count("recording_processing_jobs"), 0)
        self.assertEqual(self.count("product_recordings"), 0)
