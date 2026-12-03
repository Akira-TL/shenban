import hashlib
import os
from datetime import timedelta
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4

from shenban.product.recording_uploads.models import PracticeRecordingRef, RecordingJob, ReserveUpload
from shenban.product.recording_uploads.policy import approve_test_capture
from shenban.product.responses import ApiReply
from shenban.product.training_practice.models import SubmitAttempt
from tests.product.recording_uploads.support import ScannerPeer
from tests.product.recording_uploads.test_upload import waveform
from tests.product.support import ChildFixture
from tests.product.training_practice.support import SESSIONS, PracticeCase


class RecordedPracticeCase(PracticeCase):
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

    def authorized_recording(self, child: ChildFixture, proof: PracticeRecordingRef, payload: bytes) -> RecordingJob:
        context = child.client.get(
            f"/api/v1/children/{child.child.child_id}/recording-upload-context", params={"purpose": "service"}
        )
        self.assertEqual(context.status_code, 200, context.text)
        request = ReserveUpload(
            child_id=UUID(child.child.child_id),
            purpose="service",
            consent_id=UUID(context.json()["data"]["consentId"]),
            mime="audio/wav",
            byte_size=len(payload),
            sha256=hashlib.sha256(payload).hexdigest(),
            expected_duration_ms=(len(payload) - 44 + 16) // 32,
            practice=proof,
        )
        response = child.client.post(
            "/api/v1/recordings/uploads", json=request.model_dump(mode="json", by_alias=True), headers=child.headers()
        )
        self.assertEqual(response.status_code, 201, response.text)
        upload = response.json()["data"]
        received = child.client.put(
            upload["uploadUrl"], content=payload, headers={**child.headers(), "Content-Type": "audio/wav"}
        )
        self.assertEqual(received.status_code, 204, received.text)
        completed = child.client.post(
            f"/api/v1/recordings/uploads/{upload['uploadId']}/complete",
            json={"sha256": request.sha256},
            headers=child.headers(),
        )
        self.assertEqual(completed.status_code, 202, completed.text)
        job_id = completed.json()["data"]["jobId"]
        deadline = monotonic() + 10
        while monotonic() < deadline:
            lookup = child.client.get(f"/api/v1/jobs/{job_id}")
            self.assertEqual(lookup.status_code, 200, lookup.text)
            job = ApiReply[RecordingJob].model_validate_json(lookup.content).data
            if job.status in ("succeeded", "failed", "cancelled"):
                return job
            sleep(0.08)
        self.fail("真实上传处理任务未返回终态")


class PracticeRecordingTests(RecordedPracticeCase):
    def test_recording_result_and_processing_failure_bind_exactly_to_attempt(self) -> None:
        course, (first, second) = self.course()
        child = self.child_actor(self.owner)
        approve_test_capture(
            self.settings,
            UUID(child.actor_id),
            UUID(child.child.child_id),
            "service",
            "practice-test-authority",
            self.now + timedelta(minutes=2),
            self.now + timedelta(minutes=7),
            clock=lambda: self.now,
        )
        opened = child.client.post(
            SESSIONS,
            json={"childId": self.owner.child.child_id, "contentVersionId": str(course.version_id)},
            headers=child.headers(),
        )
        self.assertEqual(opened.status_code, 201, opened.text)
        training_id = UUID(opened.json()["data"]["trainingSessionId"])
        path = f"{SESSIONS}/{training_id}/attempts"
        selected = PracticeRecordingRef(training_session_id=training_id, item_id=first.item_id, attempt_id=uuid4())
        payload = waveform()
        recorded = self.authorized_recording(child, selected, payload)
        self.assertEqual(recorded.status, "succeeded")
        assert recorded.result_ref is not None
        exercise = SubmitAttempt(
            attempt_id=selected.attempt_id,
            item_id=first.item_id,
            recording_id=UUID(recorded.result_ref),
            active_intervals=(),
        ).model_dump(mode="json", by_alias=True)
        mismatch = child.client.post(
            path, json={**exercise, "itemId": str(second.item_id)}, headers=child.headers(str(selected.attempt_id))
        )
        self.assertEqual(mismatch.status_code, 422, mismatch.text)
        attempt = child.client.post(path, json=exercise, headers=child.headers(str(selected.attempt_id)))
        self.assertEqual(attempt.status_code, 202, attempt.text)
        received = attempt.json()["data"]
        self.assertEqual(
            (received["status"], received["score"], received["recordingId"]), ("unscored", None, recorded.result_ref)
        )
        self.assertIsNone(received["scoringJobId"])
        self.assertEqual(self.peer.seen, [payload])

        self.peer.reply = b"stream: processing ERROR\0"
        retry = selected.model_copy(update={"attempt_id": uuid4()})
        failed = self.authorized_recording(child, retry, payload)
        self.assertEqual(failed.status, "failed")
        bad = child.client.post(
            path,
            json={
                "attemptId": str(retry.attempt_id),
                "itemId": str(first.item_id),
                "failedRecordingJobId": failed.job_id,
                "activeIntervals": [],
            },
            headers=child.headers(str(retry.attempt_id)),
        )
        self.assertEqual(bad.status_code, 202, bad.text)
        failure = bad.json()["data"]
        self.assertEqual(
            (failure["status"], failure["failedRecordingJobId"], failure["score"]), ("invalid", failed.job_id, None)
        )
        self.assertIn("RECORDING_PROCESSING_FAILED", failure["reasons"])
        history = child.client.get(path)
        self.assertEqual(history.json()["data"], [received, failure])
