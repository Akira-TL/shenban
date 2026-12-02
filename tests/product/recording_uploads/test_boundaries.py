import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.recording_uploads.models import PracticeRecordingRef, ReserveUpload
from shenban.product.recordings.files import storage_root

from .support import UploadCase


class BoundaryTests(UploadCase):
    def test_legacy_reservation_replays_but_cannot_gain_practice_binding(self) -> None:
        body = self.request(self.payload)
        key = str(uuid4())
        legacy = body.model_dump_json(exclude={"practice"})
        with patch.object(ReserveUpload, "model_dump_json", return_value=legacy):
            upload = self.reserve(body, key)
        self.assertEqual(self.reserve(body, key), upload)

        practice = PracticeRecordingRef(training_session_id=uuid4(), item_id=uuid4(), attempt_id=uuid4())
        bound = body.model_copy(update={"practice": practice})
        response = self.device.post(
            "/api/v1/recordings/uploads",
            json=bound.model_dump(mode="json", by_alias=True),
            headers=self.headers(key),
        )
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (409, "IDEMPOTENCY_MISMATCH"))
        self.assertEqual(self.count("recording_uploads"), 1)

    def test_practice_requires_service_and_exact_uuid_fields(self) -> None:
        service = self.request(self.payload).model_dump(mode="json", by_alias=True)
        optional = self.request(self.payload, "model_improvement").model_dump(mode="json", by_alias=True)
        practice = PracticeRecordingRef(training_session_id=uuid4(), item_id=uuid4(), attempt_id=uuid4())
        ref = practice.model_dump(mode="json", by_alias=True)
        for body, binding in (
            (optional, ref),
            (service, {"itemId": ref["itemId"]}),
            (service, {**ref, "attemptId": "invalid"}),
            (service, {**ref, "unexpected": True}),
        ):
            response = self.device.post(
                "/api/v1/recordings/uploads", json={**body, "practice": binding}, headers=self.headers()
            )
            self.assertEqual((response.status_code, response.json()["error"]["code"]), (422, "VALIDATION_FAILED"))
        self.assertEqual(self.count("recording_uploads"), 0)

    def test_object_is_size_limited_origin_checked_and_has_no_partial_staging(self) -> None:
        body = self.request(self.payload)
        upload = self.reserve(body)
        headers = {"X-CSRF-Token": self.csrf, "Content-Type": "audio/wav"}
        wrong = self.device.put(
            upload.upload_url, content=self.payload, headers={**headers, "Origin": "https://other.test"}
        )
        self.assertEqual(wrong.status_code, 403)
        self.assertEqual(
            self.device.put(upload.upload_url, content=self.payload, headers={"Content-Type": "audio/wav"}).status_code,
            403,
        )
        self.assertEqual(
            self.device.put(
                upload.upload_url, content=self.payload, headers={**headers, "Content-Type": "application/octet-stream"}
            ).status_code,
            415,
        )
        self.assertEqual(self.put(upload, self.payload[:-2]).status_code, 422)
        self.assertEqual(self.put(upload, self.payload + b"ab").status_code, 413)
        streamed = self.device.put(
            upload.upload_url, content=iter([self.payload[:50], self.payload[50:] + b"a"]), headers=headers
        )
        self.assertEqual(streamed.status_code, 413)
        corrupted = self.payload[:-1] + bytes([self.payload[-1] ^ 1])
        self.assertEqual(self.put(upload, corrupted).status_code, 422)
        self.assertEqual(self.count("recording_upload_objects"), 0)
        self.assertEqual(self.count("product_recordings"), 0)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)

    def test_unsupported_audio_silence_and_misdeclared_content_never_publish(self) -> None:
        self.approve()
        for payload, code in (
            (self.payload[:24] + (8000).to_bytes(4, "little") + self.payload[28:], "MEDIA_UNSUPPORTED"),
            (self.payload[:40] + (20).to_bytes(4, "little") + self.payload[44:], "MEDIA_UNSUPPORTED"),
            (b"NONE" + self.payload[4:], "MEDIA_UNSUPPORTED"),
            (self.payload[:44] + bytes(len(self.payload) - 44), "NO_AUDIO"),
        ):
            with self.subTest(code=code):
                body = self.request(payload)
                upload = self.reserve(body)
                self.assertEqual(self.put(upload, payload).status_code, 204)
                job = self.job(self.complete(upload, body))
                self.assertEqual((job.status, job.error_code, job.result_ref), ("failed", code, None))
        self.assertEqual(self.peer.seen, [])
        self.assertEqual(self.count("product_recordings"), 0)
        self.assertEqual(self.count("recording_upload_objects"), 0)
        body = self.request(self.payload)
        for override, status in (({"byteSize": 960046}, 413), ({"expectedDurationMs": 101}, 422)):
            response = self.device.post(
                "/api/v1/recordings/uploads",
                json={**body.model_dump(mode="json", by_alias=True), **override},
                headers=self.headers(),
            )
            self.assertEqual(response.status_code, status, response.text)

    def test_unconfigured_scanner_unavailable_and_infected_verdicts_do_not_publish(self) -> None:
        body = self.request(self.payload)
        with patch.dict(os.environ, {"SHENBAN_RECORDING_CLAMD_SOCKET": ""}):
            context = self.context_for("service")
            self.assertFalse(context.available)
            response = self.device.post(
                "/api/v1/recordings/uploads", json=body.model_dump(mode="json", by_alias=True), headers=self.headers()
            )
            self.assertEqual((response.status_code, response.json()["error"]["code"]), (503, "SCANNER_UNAVAILABLE"))
        for reply, code in (
            (b"stream: Controlled.Test FOUND\0", "MEDIA_REJECTED"),
            (b"UNKNOWN\0", "SCANNER_UNAVAILABLE"),
        ):
            self.peer.reply = reply
            upload = self.reserve(body)
            self.assertEqual(self.put(upload, self.payload).status_code, 204)
            job = self.job(self.complete(upload, body))
            self.assertEqual((job.status, job.error_code, job.result_ref), ("failed", code, None))
        self.assertEqual(self.peer.seen, [self.payload, self.payload])
        self.assertEqual(self.count("product_recordings"), 0)
        self.assertEqual(self.count("recording_upload_objects"), 0)

    def test_current_consent_and_server_approved_material_are_independent(self) -> None:
        wrong_samples = self.payload[:44] + b"\x03\x01" * ((len(self.payload) - 44) // 2)
        body = self.request(wrong_samples)
        response = self.device.post(
            "/api/v1/recordings/uploads", json=body.model_dump(mode="json", by_alias=True), headers=self.headers()
        )
        self.assertEqual(response.status_code, 503)
        self.assertTrue(self.context_for("service").fixture_only)
        denied = self.device.get(
            f"/api/v1/children/{self.child}/recording-upload-context", params={"purpose": "voice_synthesis"}
        )
        self.assertEqual(denied.status_code, 403)
        optional = self.request(self.payload, "model_improvement")
        invalid = optional.model_copy(update={"consent_id": body.consent_id})
        wrong = self.device.post(
            "/api/v1/recordings/uploads", json=invalid.model_dump(mode="json", by_alias=True), headers=self.headers()
        )
        self.assertEqual(wrong.status_code, 403)
        upload = self.reserve(optional)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        revoke = self.device.post(
            f"/api/v1/consents/{optional.consent_id}/revoke",
            json={"reason": "受控撤回用途", "expectedRevision": 1},
            headers=self.headers(),
        )
        self.assertEqual(revoke.status_code, 200, revoke.text)
        deletion = self.device.get("/api/v1/jobs/" + revoke.json()["data"]["impactJobId"])
        self.assertEqual(deletion.json()["data"]["kind"], "deletion")
        late = self.device.post(
            f"/api/v1/recordings/uploads/{upload.upload_id}/complete",
            json={"sha256": optional.sha256},
            headers=self.headers(),
        )
        self.assertEqual(late.status_code, 403)
        self.assertEqual(self.count("recording_processing_jobs"), 0)
        self.assertEqual(self.count("product_recordings"), 0)

    def test_different_actor_other_child_and_changed_origin_cannot_submit(self) -> None:
        owner2 = self.registered_child()
        body = self.request(self.payload)
        upload = self.reserve(body)
        header = {**owner2.headers(), "Content-Type": "audio/wav"}
        response = owner2.client.put(upload.upload_url, content=self.payload, headers=header)
        self.assertEqual(response.status_code, 404)
        wrong = body.model_copy(update={"child_id": UUID(owner2.child.child_id)})
        response = self.device.post(
            "/api/v1/recordings/uploads", json=wrong.model_dump(mode="json", by_alias=True), headers=self.headers()
        )
        self.assertIn(response.status_code, (403, 404))
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        with connect(self.settings) as connection:
            connection.execute("UPDATE product_children SET data_origin='real' WHERE child_id=?", (self.child,))
        late = self.device.post(
            f"/api/v1/recordings/uploads/{upload.upload_id}/complete",
            json={"sha256": body.sha256},
            headers=self.headers(),
        )
        self.assertIn(late.status_code, (403, 404, 503))
        self.assertEqual(self.count("recording_processing_jobs"), 0)

    def test_relation_revoked_after_scan_started_prevents_publication(self) -> None:
        entered, release = Event(), Event()

        def scanning() -> None:
            entered.set()
            if not release.wait(8):
                raise RuntimeError("受控扫描未释放")

        self.peer.after_receive = scanning
        body = self.request(self.payload)
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        with ThreadPoolExecutor(max_workers=1) as executor:
            completing = executor.submit(self.complete, upload, body)
            try:
                self.assertTrue(entered.wait(8))
                with connect(self.settings) as connection:
                    connection.execute(
                        "UPDATE guardian_children SET status='revoked',revision=revision+1 WHERE child_id=?",
                        (self.child,),
                    )
            finally:
                release.set()
            job_id = completing.result()
        self.assertIn(self.device.get(f"/api/v1/jobs/{job_id}").status_code, (403, 404))
        with connect(self.settings) as connection:
            status = connection.execute(
                "SELECT status FROM recording_processing_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
        self.assertEqual(status, ("failed",))
        self.assertEqual(self.count("product_recordings"), 0)
        self.assertEqual(self.count("recording_upload_objects"), 0)
        self.assertFalse(list(storage_root(self.settings).glob("*.wav")))
