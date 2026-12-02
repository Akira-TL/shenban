from dataclasses import replace
from datetime import timedelta
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from shenban.product.access import ProductAccess
from shenban.product.database import ProductSettings, connect
from shenban.product.recording_uploads import worker
from shenban.product.recording_uploads.codec import DecodedWave
from shenban.product.recording_uploads.models import (
    CompleteUpload,
    DeleteRecording,
    DeletionAccepted,
    JobAccepted,
    RecordingDeletionJob,
    RecordingJob,
)
from shenban.product.recordings.files import storage_root
from shenban.product.recovery.replay import replay
from shenban.product.recovery.snapshot import copy_snapshot
from shenban.product.responses import ApiReply
from tests.product.recording_uploads.support import UploadCase
from tests.product.recording_uploads.test_upload import waveform
from tests.product.support import ChildFixture


class PendingRecordingRecoveryTests(UploadCase):
    def registered_child(self, *, model_improvement: bool = False) -> ChildFixture:
        if self.settings.erasure_ledger_path is None:
            live = self.root / "live"
            live.mkdir(mode=0o700)
            self.settings = replace(
                self.settings,
                database_path=live / "state.sqlite3",
                erasure_ledger_path=self.root / "erasure.sqlite3",
            )
        with patch("shenban.product.adaptation.routes.maintain"):
            return super().registered_child(model_improvement=model_improvement)

    def snapshot_settings(self) -> ProductSettings:
        backup = self.root / "backup"
        backup.mkdir(mode=0o700)
        return replace(self.settings, database_path=backup / self.settings.database_path.name)

    def staged_size(self, settings: ProductSettings, upload_id: str) -> int | None:
        with connect(settings) as connection:
            row = connection.execute(
                "SELECT length(payload) FROM recording_upload_objects WHERE upload_id=?", (upload_id,)
            ).fetchone()
        return int(row[0]) if row is not None else None

    def assert_playable(self, recording_id: str, byte_size: int) -> None:
        result = self.device.get(f"/api/v1/recordings/{recording_id}/media", params={"purpose": "service"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.content[:4], b"RIFF")
        self.assertEqual(len(result.content), byte_size)

    def terminal_job(self, job_id: str) -> RecordingJob:
        deadline = monotonic() + 10
        job = self.job(job_id)
        while job.status in ("queued", "running") and monotonic() < deadline:
            sleep(0.02)
            job = self.job(job_id)
        return job

    def test_replay_erases_staged_upload_from_before_complete(self) -> None:
        self.assert_replay_erases_pending_upload(with_publish_intent=False)

    def test_replay_erases_pending_upload_with_publish_intent(self) -> None:
        self.assert_replay_erases_pending_upload(with_publish_intent=True)

    def assert_replay_erases_pending_upload(self, *, with_publish_intent: bool) -> None:
        target_body = self.request(self.payload)
        target = self.reserve(target_body)
        self.assertEqual(self.put(target, self.payload).status_code, 204)
        control = self.reserve(target_body)
        self.assertEqual(self.put(control, self.payload).status_code, 204)
        control_payload = waveform(120)
        control_body = self.request(control_payload)
        published_control = self.reserve(control_body)
        self.assertEqual(self.put(published_control, control_payload).status_code, 204)
        control_job = self.terminal_job(self.complete(published_control, control_body))
        self.assertEqual(control_job.status, "succeeded", control_job.error_code)
        retained = control_job.result_ref
        assert retained is not None
        self.assert_playable(retained, len(control_payload))

        saved = self.snapshot_settings()
        complete_key = str(uuid4())
        if with_publish_intent:
            publish = worker.publish

            def capture_before_publish(
                access: ProductAccess, work: worker.Claim, payload: bytes, measured: DecodedWave, job_id: str
            ) -> None:
                copy_snapshot(access.settings, saved)
                publish(access, work, payload, measured, job_id)

            with patch.object(worker, "publish", new=capture_before_publish):
                published = self.terminal_job(self.complete(target, target_body, complete_key))
        else:
            copy_snapshot(self.settings, saved)
            published = self.terminal_job(self.complete(target, target_body, complete_key))

        self.assertEqual(published.status, "succeeded", published.error_code)
        erased = published.result_ref
        assert erased is not None
        self.assertEqual(self.staged_size(saved, target.upload_id), len(self.payload))
        self.assertEqual(self.staged_size(saved, control.upload_id), len(self.payload))
        with connect(saved) as connection:
            pending = connection.execute(
                "SELECT job.job_id,job.status,intent.recording_id FROM recording_processing_jobs AS job "
                "LEFT JOIN recording_publish_intents AS intent USING (recording_id) WHERE job.upload_id=?",
                (target.upload_id,),
            ).fetchone()
            if with_publish_intent:
                self.assertEqual(pending, (published.job_id, "running", erased))
            else:
                self.assertIsNone(pending)
            self.assertEqual(
                [row[0] for row in connection.execute("SELECT recording_id FROM product_recordings")], [retained]
            )

        self.assert_playable(erased, len(self.payload))
        source_file = storage_root(self.settings) / f"{erased}.wav"
        self.assertTrue(source_file.is_file())
        path = f"/api/v1/recordings/{erased}"
        deletion_body = DeleteRecording(reason="撤回已发布的合成录音", expected_revision=1).model_dump(by_alias=True)
        deletion_headers = self.headers(str(uuid4()))
        accepted = self.device.request("DELETE", path, json=deletion_body, headers=deletion_headers)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        deletion_id = ApiReply[DeletionAccepted].model_validate_json(accepted.content).data.deletion_job_id
        receipt_path = f"/api/v1/jobs/{deletion_id}"
        receipt = self.device.get(receipt_path)
        self.assertEqual(receipt.status_code, 200, receipt.text)
        original = ApiReply[RecordingDeletionJob].model_validate_json(receipt.content).data
        self.assertEqual((original.status, original.result_ref), ("succeeded", erased))
        self.assertFalse(source_file.exists())

        if with_publish_intent:
            self.now += timedelta(seconds=61)
        replay(saved, clock=lambda: self.now)
        with self.subTest("离线重放清除目标暂存"):
            self.assertIsNone(self.staged_size(saved, target.upload_id))
        with self.subTest("离线重放保留对照暂存"):
            self.assertEqual(self.staged_size(saved, control.upload_id), len(self.payload))

        self.settings = saved
        with self.client() as restored:
            restored.cookies.update(self.device.cookies)
            self.device = restored
            with self.subTest("原监护人读取原删除回执"):
                receipt = restored.get(receipt_path)
                self.assertEqual(receipt.status_code, 200, receipt.text)
                recovered = ApiReply[RecordingDeletionJob].model_validate_json(receipt.content).data
                self.assertEqual(
                    (recovered.job_id, recovered.status, recovered.result_ref), (deletion_id, "succeeded", erased)
                )
                self.assertEqual(recovered.input_snapshot, original.input_snapshot)
            with self.subTest("完成原上传不能重新发布"):
                repeated = restored.post(
                    f"/api/v1/recordings/uploads/{target.upload_id}/complete",
                    json=CompleteUpload(sha256=target_body.sha256).model_dump(by_alias=True),
                    headers=self.headers(complete_key),
                )
                if repeated.status_code == 202:
                    result = ApiReply[JobAccepted].model_validate_json(repeated.content).data
                    retried = self.terminal_job(result.job_id)
                    self.assertIn(retried.status, ("cancelled", "failed"), retried.error_code)
                    self.assertIsNone(retried.result_ref)
                else:
                    self.assertIn(repeated.status_code, (404, 409, 410), repeated.text)
            with self.subTest("恢复副本只保留已发布的对照录音"):
                self.assertCountEqual([file.name for file in storage_root(saved).glob("*.wav")], [f"{retained}.wav"])
            with self.subTest("重用原删除业务键"):
                repeated = restored.request("DELETE", path, json=deletion_body, headers=deletion_headers)
                self.assertEqual(repeated.status_code, 202, repeated.text)
                self.assertEqual(
                    ApiReply[DeletionAccepted].model_validate_json(repeated.content).data.deletion_job_id, deletion_id
                )
            with self.subTest("已发布的对照录音仍可读取"):
                self.assert_playable(retained, len(control_payload))
            with self.subTest("对照上传仍能完成发布"):
                recovered_control = self.terminal_job(self.complete(control, target_body))
                self.assertEqual(recovered_control.status, "succeeded", recovered_control.error_code)
                assert recovered_control.result_ref is not None
                self.assert_playable(recovered_control.result_ref, len(self.payload))
