import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta
from threading import Event
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from httpx import Response

from shenban.product.grants.models import GrantScope
from shenban.product.recording_uploads.models import (
    AssessmentRecordingRef,
    JobAccepted,
    RecordingJob,
    ReserveUpload,
    UploadContext,
    UploadReservation,
)
from shenban.product.recording_uploads.policy import approve_test_capture
from shenban.product.recordings.models import SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording
from shenban.product.recordings.wave_fixture import write_synthetic_wave
from shenban.product.responses import ApiReply
from tests.product.assessments.support import ASSESSMENTS, AssessmentCase
from tests.product.recording_uploads.support import ScannerPeer
from tests.product.recording_uploads.test_upload import waveform


class AssessmentRecordingTests(AssessmentCase):
    staff_actions: tuple[GrantScope, ...] = ("assessment.write", "audio.read")

    def client(self) -> TestClient:
        self.application.router.lifespan_context = lambda _: nullcontext()
        return super().client()

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "SHENBAN_RECORDING_TEST_RETENTION_SECONDS": "600",
                    "SHENBAN_RECORDING_CLAMD_SOCKET": "/controlled/scan.sock",
                },
            )
        )
        self.peer = ScannerPeer()
        self.enterContext(patch("shenban.product.recording_uploads.scanner.connect_scanner", self.peer.connect))
        self.addCleanup(self.peer.join)
        self.grant = self.grant_assessment()
        self.scale = self.demonstration()
        self.task = self.create_task(self.scale)
        self.question = str(self.scale.questions[0].question_id)
        self.child_id = self.family.child.child_id

    @property
    def context_path(self) -> str:
        return f"{ASSESSMENTS}/{self.task}/questions/{self.question}/recording-context"

    def transition(self, action: str, revision: int) -> None:
        response = self.staff.client.post(
            f"{ASSESSMENTS}/{self.task}/transition",
            json={"action": action, "expectedRevision": revision},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(response.status_code, 200, response.text)

    def permit(self) -> str:
        return approve_test_capture(
            self.settings,
            UUID(self.staff.user_id),
            UUID(self.child_id),
            "service",
            "controlled-assessment-capture",
            self.now + timedelta(minutes=3),
            self.now + timedelta(minutes=7),
            clock=lambda: self.now,
        )

    def context(self) -> UploadContext:
        response = self.staff.client.get(self.context_path, headers=self.org_headers)
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[UploadContext].model_validate_json(response.content).data

    def request(self, payload: bytes, duration: int) -> ReserveUpload:
        return ReserveUpload(
            child_id=UUID(self.child_id),
            purpose="service",
            consent_id=UUID(self.context().consent_id),
            mime="audio/wav",
            byte_size=len(payload),
            expected_duration_ms=duration,
            sha256=hashlib.sha256(payload).hexdigest(),
            assessment=AssessmentRecordingRef(
                org_id=UUID(self.org_id), assessment_id=UUID(self.task), question_id=UUID(self.question)
            ),
        )

    def reserve(self, body: ReserveUpload) -> UploadReservation:
        response = self.staff.client.post(
            "/api/v1/recordings/uploads",
            json=body.model_dump(mode="json", by_alias=True),
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return ApiReply[UploadReservation].model_validate_json(response.content).data

    def put(self, upload: UploadReservation, payload: bytes, org_id: str) -> Response:
        response: Response = self.staff.client.put(
            upload.upload_url,
            content=payload,
            headers={**self.staff.headers(org_id), "Content-Type": "audio/wav"},
        )
        return response

    def complete_upload(self, upload: UploadReservation, body: ReserveUpload) -> RecordingJob:
        headers = self.staff.headers(self.org_id)
        del headers["X-Organization-ID"]
        response = self.staff.client.post(
            f"/api/v1/recordings/uploads/{upload.upload_id}/complete",
            json={"sha256": body.sha256},
            headers=headers,
        )
        self.assertEqual(response.status_code, 202, response.text)
        job = ApiReply[JobAccepted].model_validate_json(response.content).data
        response = self.staff.client.get(f"/api/v1/jobs/{job.job_id}", headers=self.org_headers)
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[RecordingJob].model_validate_json(response.content).data

    def test_context_requires_active_question_and_explicit_capture_permit(self) -> None:
        pending = self.staff.client.get(self.context_path, headers=self.org_headers)
        self.assertEqual(pending.status_code, 409, pending.text)
        self.transition("start", 1)
        wrong_question = self.context_path.replace(self.question, str(uuid4()))
        self.assertEqual(self.staff.client.get(wrong_question, headers=self.org_headers).status_code, 404)
        self.assertEqual(self.staff.client.get(self.context_path).status_code, 422)
        self.assertFalse(self.context().available)
        self.permit()
        context = self.context()
        self.assertEqual((context.child_id, context.purpose), (self.child_id, "service"))
        self.assertTrue(context.available)
        self.assertFalse(context.fixture_only)
        self.assertEqual((context.max_duration_ms, context.max_bytes), (60_000, 1_920_044))

    def test_real_upload_can_be_answer_evidence_and_audio_read_is_independent(self) -> None:
        self.transition("start", 1)
        self.permit()
        payload = waveform(60_000)
        body = self.request(payload, 60_000)
        upload = self.reserve(body)
        other_org = str(uuid4())
        self.assertEqual(self.put(upload, payload, other_org).status_code, 403)
        accepted = self.put(upload, payload, self.org_id)
        self.assertEqual(accepted.status_code, 204, accepted.text)
        job = self.complete_upload(upload, body)
        self.assertEqual(job.status, "succeeded", job.error_code)
        self.assertIsNotNone(job.result_ref)
        self.assertEqual(self.peer.seen, [payload])
        media = f"/api/v1/recordings/{job.result_ref}/media?purpose=service"
        self.assertEqual(self.staff.client.get(media, headers=self.org_headers).status_code, 403)

        detail = f"{ASSESSMENTS}/{self.task}"
        saved = self.staff.client.put(
            f"{detail}/answers/{self.question}",
            json={"recordingId": job.result_ref, "advance": True, "expectedRevision": 2},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        second = str(self.scale.questions[1].question_id)
        self.assertEqual(saved.json()["data"]["cursor"], second)
        repeated = self.staff.client.put(
            f"{detail}/answers/{second}",
            json={"recordingId": job.result_ref, "expectedRevision": 3},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(repeated.status_code, 404, repeated.text)
        second_answer = self.staff.client.put(
            f"{detail}/answers/{second}",
            json={"observation": "可独立记录文字观察", "advance": True, "expectedRevision": 3},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(second_answer.status_code, 200, second_answer.text)
        completed = self.staff.client.post(
            f"{detail}/complete", json={"expectedRevision": 4}, headers=self.staff.headers(self.org_id)
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(completed.json()["data"]["assessmentStatus"], "completed")

        audio = self.grant.model_copy(
            update={"scopes": ("assessment.write", "audio.read"), "status": "configured", "expected_revision": 2}
        )
        self.save_grant(self.family, self.org_id, audio)
        self.save_grant(self.family, self.org_id, audio.model_copy(update={"status": "active", "expected_revision": 3}))
        ranged = {**self.org_headers, "Range": "bytes=-18"}
        played = self.staff.client.get(media, headers=ranged)
        self.assertEqual(played.status_code, 206)
        self.assertEqual(played.content, payload[-18:])
        self.assertEqual(self.staff.client.get(media, headers={"X-Organization-ID": other_org}).status_code, 403)
        self.assertEqual(self.family.client.get(media).status_code, 403)
        self.now += timedelta(minutes=7)
        self.assertEqual(self.staff.client.get(media, headers=ranged).status_code, 410)
        revoked = audio.model_copy(update={"status": "revoked", "expected_revision": 4})
        self.save_grant(self.family, self.org_id, revoked)
        self.assertEqual(self.staff.client.get(media, headers=ranged).status_code, 403)

    def test_ordinary_fixture_cannot_be_selected_and_pausing_in_flight_invalidates_capture(self) -> None:
        self.transition("start", 1)
        source = self.root / "ordinary-setup.wav"
        write_synthetic_wave(source, duration_ms=100)
        ordinary = stage_synthetic_recording(
            self.settings,
            SyntheticRecordingInput(
                input_path=source,
                child_id=UUID(self.child_id),
                actor_id=UUID(self.family.actor_id),
                purpose="service",
                retention_until=self.now + timedelta(minutes=5),
                operation_id=uuid4(),
            ),
            clock=lambda: self.now,
        )
        refused = self.staff.client.put(
            f"{ASSESSMENTS}/{self.task}/answers/{self.question}",
            json={"recordingId": ordinary.recording_id, "expectedRevision": 2},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(refused.status_code, 404, refused.text)

        self.permit()
        payload = waveform()
        body = self.request(payload, 100)
        upload = self.reserve(body)
        published = self.put(upload, payload, self.org_id)
        self.assertEqual(published.status_code, 204, published.text)
        entered, release = Event(), Event()

        def scanning() -> None:
            entered.set()
            if not release.wait(8):
                raise RuntimeError("受控扫描未得到测试释放")

        self.peer.after_receive = scanning
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(self.complete_upload, upload, body)
            try:
                self.assertTrue(entered.wait(10))
                self.transition("pause", 2)
                self.transition("resume", 3)
            finally:
                release.set()
            job = pending.result(timeout=15)
        self.assertEqual((job.status, job.result_ref, job.error_code), ("failed", None, "STATE_TRANSITION_INVALID"))
