import time
from datetime import timedelta
from pathlib import Path
from threading import Event
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx import Response

from shenban.api.app import create_app
from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.product.database import connect
from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.responses import ApiReply
from tests.product.expression_sessions.support import ExpressionBody, ExpressionCase, path
from tests.product.recordings.support import RecordingCase


class RecognitionProbe:
    def __init__(self) -> None:
        self.entered = Event()
        self.release = Event()
        self.finished = Event()
        self.output = "我想喝水。"
        self.calls = 0

    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        if path.read_bytes()[:4] != b"RIFF" or model != "adapted":
            raise AssertionError("识别必须读取已授权的原始 WAV，并调用已配置模型")
        text = self.output
        self.calls += 1
        self.entered.set()
        if not self.release.wait(10):
            raise RuntimeError("测试未释放识别过程")
        self.finished.set()
        return Recognition(text=text, model_version="实际接口测试用适配器")


class RecognitionTests(RecordingCase, ExpressionCase):
    def setUp(self) -> None:
        self.probe = RecognitionProbe()
        super().setUp()
        self.addCleanup(self.probe.release.set)
        self.audio = self.stage()
        self.expression = self.created(
            self.owner,
            ExpressionBody(
                source="audio", sceneId=str(self.daily(self.owner).scene_id), recordingId=self.audio.recording_id
            ),
        )

    def client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(self.probe, self.root / "audio"),
                product_settings=self.settings,
                product_clock=lambda: self.now,
            ),
            base_url="https://testserver",
        )

    def start(self, key: str, *, revision: int = 1) -> Response:
        response: Response = self.owner.client.post(
            f"/api/v1/expression-sessions/{self.expression.session_id}/recognize",
            json={"expectedRevision": revision},
            headers=self.owner.headers(key),
        )
        return response

    def get_expression(self) -> ExpressionSession:
        response = self.owner.client.get(f"{path(self.owner.child.child_id)}/{self.expression.session_id}")
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[ExpressionSession].model_validate_json(response.content).data

    def wait_job(self, job: str, expected: str) -> Response:
        limit = time.monotonic() + 6
        while True:
            result: Response = self.owner.client.get(f"/api/v1/jobs/{job}")
            self.assertEqual(result.status_code, 200, result.text)
            if result.json()["data"]["status"] == expected:
                return result
            if time.monotonic() >= limit:
                self.fail(f"识别任务未进入 {expected}: {result.text}")
            time.sleep(0.04)

    def test_running_and_success_preserve_raw_text_and_create_one_job(self) -> None:
        key = str(uuid4())
        accepted = self.start(key)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job_id = accepted.json()["data"]["inferenceJobId"]
        self.assertTrue(self.probe.entered.wait(5))
        running = self.wait_job(job_id, "running").json()["data"]
        self.assertIsNone(running["progress"])
        self.assertIsNone(running["resultRef"])
        self.assertEqual(self.get_expression().status, "recognizing")
        self.assertEqual(self.start(key).json()["data"]["inferenceJobId"], job_id)
        self.assertEqual(self.start(key, revision=2).status_code, 409)
        sibling = self.registered_child()
        self.assertIn(sibling.client.get(f"/api/v1/jobs/{job_id}").status_code, (403, 404))
        self.probe.release.set()
        succeeded = self.wait_job(job_id, "succeeded").json()["data"]
        current = self.get_expression()
        self.assertEqual(succeeded["resultRef"], str(current.session_id))
        self.assertEqual(succeeded["resultRevision"], current.revision)
        self.assertEqual(
            (current.status, current.raw_text, current.edit_draft),
            (
                "awaiting_confirmation",
                "我想喝水。",
                "我想喝水。",
            ),
        )
        self.assertEqual(current.candidates, ("我想喝水。",))
        self.assertEqual(current.model_version, "实际接口测试用适配器")
        self.assertIsNone(current.confidence)
        self.assertIsNone(current.confirmed_text)
        self.assertEqual(self.probe.calls, 1)
        self.assertEqual(len(current.candidate_ids), 1)
        confirmation = self.owner.client.post(
            f"/api/v1/expression-sessions/{current.session_id}/confirm",
            json={
                "confirmedText": "我想喝温水。",
                "selectedCandidateId": str(current.candidate_ids[0]),
                "expectedRevision": current.revision,
            },
            headers=self.owner.headers(),
        )
        self.assertEqual(confirmation.status_code, 200, confirmation.text)
        confirmed = self.get_expression()
        self.assertEqual(confirmed.raw_text, current.raw_text)
        self.assertEqual(confirmed.candidates, current.candidates)
        self.assertEqual(confirmed.model_version, current.model_version)
        self.assertEqual(confirmed.confirmed_text, "我想喝温水。")
        receipt = confirmation.json()["data"]
        with connect(self.settings) as connection:
            saved = connection.execute(
                "SELECT raw_text,duration_ms,recording_id FROM product_expression_records WHERE record_id=?",
                (receipt["recordId"],),
            ).fetchone()
        self.assertEqual(saved, (current.raw_text, 1000, self.audio.recording_id))
        record_path = "/api/v1/expression-records/" + receipt["recordId"]
        detail = self.owner.client.get(record_path)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["data"]["rawText"], current.raw_text)
        source = detail.json()["data"]["audioUrl"]
        self.assertEqual(source, f"/api/v1/recordings/{self.audio.recording_id}/media?purpose=service")
        captured = self.owner.client.get(source)
        self.assertEqual(captured.status_code, 200)
        self.assertEqual(captured.content[:4], b"RIFF")
        changed = self.owner.client.patch(
            record_path,
            json={"expectedRevision": 1, "confirmedText": "我想要一杯温水。"},
            headers=self.owner.headers(),
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["data"]["rawText"], current.raw_text)
        self.assertEqual(self.get_expression().confirmed_text, "我想喝温水。")
        self.now = self.audio.retention_until
        expired = self.owner.client.get(record_path)
        self.assertEqual(expired.status_code, 200, expired.text)
        self.assertIsNone(expired.json()["data"]["audioUrl"])
        self.assertIsNone(expired.json()["data"]["recordingId"])
        self.assertEqual(expired.json()["data"]["rawText"], current.raw_text)

    def test_cancel_while_recognizer_is_running_fences_late_result(self) -> None:
        accepted = self.start(str(uuid4()))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job_id = accepted.json()["data"]["inferenceJobId"]
        self.assertTrue(self.probe.entered.wait(5))
        revision = accepted.json()["meta"]["revision"]
        key = str(uuid4())
        cancel_path = f"/api/v1/expression-sessions/{self.expression.session_id}/cancel"
        wrong = self.owner.client.post(
            cancel_path, json={"expectedRevision": revision - 1}, headers=self.owner.headers()
        )
        self.assertEqual(wrong.status_code, 409)
        first = self.owner.client.post(
            cancel_path, json={"expectedRevision": revision}, headers=self.owner.headers(key)
        )
        self.assertEqual(first.status_code, 200, first.text)
        replay = self.owner.client.post(
            cancel_path, json={"expectedRevision": revision}, headers=self.owner.headers(key)
        )
        self.assertEqual(replay.json()["data"], first.json()["data"])
        replacement = self.created(
            self.owner,
            ExpressionBody(
                source="audio",
                sceneId=str(self.expression.scene_id),
                recordingId=self.audio.recording_id,
            ),
        )
        self.probe.output = "请帮帮我"
        later = self.owner.client.post(
            f"/api/v1/expression-sessions/{replacement.session_id}/recognize",
            json={"expectedRevision": replacement.revision},
            headers=self.owner.headers(),
        )
        self.assertEqual(later.status_code, 202, later.text)
        self.probe.release.set()
        self.wait_job(later.json()["data"]["inferenceJobId"], "succeeded")
        self.assertEqual(self.probe.calls, 2)
        self.wait_job(job_id, "cancelled")
        current = self.get_expression()
        self.assertEqual(current.status, "cancelled")
        self.assertIsNone(current.raw_text)
        self.assertEqual(current.candidates, ())
        newest = self.owner.client.get(f"{path(self.owner.child.child_id)}/{replacement.session_id}")
        later_result = ApiReply[ExpressionSession].model_validate_json(newest.content).data
        self.assertEqual(later_result.raw_text, "请帮帮我")
        self.assertIsNone(later_result.confirmed_text)

    def test_no_transcript_and_retry_use_distinct_jobs_without_guessed_text(self) -> None:
        self.probe.output = ""
        accepted = self.start(str(uuid4()))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        original = accepted.json()["data"]["inferenceJobId"]
        self.probe.release.set()
        failed = self.wait_job(original, "failed").json()["data"]
        current = self.get_expression()
        self.assertEqual(failed["errorCode"], "NO_TRANSCRIPT")
        self.assertEqual((current.status, current.raw_text, current.candidates), ("failed", None, ()))
        self.assertEqual(self.start(str(uuid4()), revision=current.revision).status_code, 409)
        self.probe.output = "我想休息。"
        retry_path = f"/api/v1/jobs/{original}/retry"
        retry = {"expectedRevision": failed["revision"], "reason": "重新核对本次录音"}
        key = str(uuid4())
        first = self.owner.client.post(retry_path, json=retry, headers=self.owner.headers(key))
        self.assertEqual(first.status_code, 202, first.text)
        job_id = first.json()["data"]["jobId"]
        self.assertNotEqual(job_id, original)
        self.assertEqual(first.json()["data"]["parentJobId"], original)
        replay = self.owner.client.post(retry_path, json=retry, headers=self.owner.headers(key))
        self.assertEqual(replay.json()["data"]["jobId"], job_id)
        altered = self.owner.client.post(
            retry_path, json={**retry, "reason": "其他操作"}, headers=self.owner.headers(key)
        )
        self.assertEqual(altered.status_code, 409)
        self.wait_job(job_id, "succeeded")
        self.assertEqual(self.get_expression().raw_text, "我想休息。")
        self.assertEqual(self.probe.calls, 2)

    def test_consent_revoked_while_running_stops_result_publication(self) -> None:
        accepted = self.start(str(uuid4()))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job_id = accepted.json()["data"]["inferenceJobId"]
        self.assertTrue(self.probe.entered.wait(5))
        self.assertEqual(self.revoke_service(self.owner).status_code, 200)
        self.probe.release.set()
        self.assertTrue(self.probe.finished.wait(3))
        limit = time.monotonic() + 5
        while True:
            with connect(self.settings) as connection:
                result = connection.execute(
                    "SELECT status,error_code FROM expression_recognition_jobs WHERE job_id=?", (job_id,)
                ).fetchone()
            if result[0] == "failed":
                break
            if time.monotonic() >= limit:
                self.fail("同意失效后仍未停止发布")
            time.sleep(0.04)
        self.assertEqual(result, ("failed", "INFERENCE_ACCESS_LOST"))
        with connect(self.settings) as connection:
            invariant = connection.execute(
                "SELECT COUNT(*) FROM product_expression_session_versions "
                "WHERE session_id=? AND json_extract(snapshot_json, '$.rawText') IS NOT NULL",
                (str(self.expression.session_id),),
            ).fetchone()
        self.assertEqual(invariant, (0,))
        self.assertIn(self.owner.client.get(f"/api/v1/jobs/{job_id}").status_code, (403, 404))

    def test_deadline_fences_late_text_without_assigning_progress(self) -> None:
        accepted = self.start(str(uuid4()))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job_id = accepted.json()["data"]["inferenceJobId"]
        self.assertTrue(self.probe.entered.wait(5))
        self.now += timedelta(minutes=4)
        self.probe.release.set()
        result = self.wait_job(job_id, "failed").json()["data"]
        self.assertEqual(result["errorCode"], "INFERENCE_TIMEOUT")
        self.assertIsNone(result["resultRef"])
        self.assertIsNone(result["progress"])
        self.assertIsNone(self.get_expression().raw_text)
