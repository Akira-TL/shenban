import os
from contextlib import ExitStack
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from httpx import Response

from shenban.product.database import connect
from shenban.product.recordings.files import storage_root
from shenban.product.recordings.models import SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording
from shenban.product.recovery.ledger import RecoveryError
from shenban.product.recovery.replay import replay
from shenban.product.recovery.snapshot import snapshot
from tests.product.recordings.support import RecordingCase
from tests.product.scenes.support import SceneTestCase
from tests.product.support import ChildFixture


class RecordingRecoveryTests(SceneTestCase):
    def setUp(self) -> None:
        super().setUp()
        live = self.root / "store"
        live.mkdir(mode=0o700)
        self.settings = replace(
            self.settings, database_path=live / "state.sqlite3", erasure_ledger_path=self.root / "erasure.sqlite3"
        )
        self.wave = self.root / "synthetic.wav"
        RecordingCase.write_wave(self.wave)

    def record(self, owner: ChildFixture) -> str:
        return stage_synthetic_recording(
            self.settings,
            SyntheticRecordingInput(
                input_path=self.wave,
                child_id=UUID(owner.child.child_id),
                actor_id=UUID(owner.actor_id),
                purpose="service",
                retention_until=self.now + timedelta(hours=1),
                operation_id=uuid4(),
            ),
            clock=lambda: self.now,
        ).recording_id

    @staticmethod
    def erase(owner: ChildFixture, path: str, key: str, reason: str = "不再保留这份录音") -> Response:
        response: Response = owner.client.request(
            "DELETE", path, json={"reason": reason, "expectedRevision": 1}, headers=owner.headers(key)
        )
        return response

    def test_replays_single_published_recording_from_media_snapshot(self) -> None:
        with ExitStack() as service:
            with patch.object(self, "addCleanup", side_effect=service.callback):
                owner = self.registered_child()
            target = self.record(owner)
            control = self.record(owner)
            endpoint = f"/api/v1/recordings/{target}"
            self.assertEqual(owner.client.get(endpoint + "/media?purpose=service").status_code, 200)

        stage = self.root / "restored"
        snapshot(self.settings, stage)
        staged = replace(self.settings, database_path=stage / self.settings.database_path.name)
        target_file: Path = storage_root(staged) / f"{target}.wav"
        self.assertTrue(target_file.exists())
        operation = str(uuid4())
        with self.client() as live:
            live.cookies.update(owner.client.cookies)
            accepted = self.erase(replace(owner, client=live), endpoint, operation)
            self.assertEqual(accepted.status_code, 202, accepted.text)
            job = accepted.json()["data"]["deletionJobId"]
            original = live.get(f"/api/v1/jobs/{job}").json()["data"]
            self.assertEqual((original["status"], original["resultRef"]), ("succeeded", target))
            self.assertEqual(live.get(endpoint).status_code, 404)
            self.assertEqual(live.get(endpoint + "/media?purpose=service").status_code, 404)
        self.assertFalse((storage_root(self.settings) / f"{target}.wav").exists())

        self.settings = staged
        with self.assertRaises(RecoveryError):
            self.client()
        replayed = replay(staged, clock=lambda: self.now)
        self.assertFalse(target_file.exists())
        self.assertEqual(replayed, 1)
        self.assertEqual(replay(staged, clock=lambda: self.now), 0)
        with self.client() as restored:
            restored.cookies.update(owner.client.cookies)
            self.assertEqual(restored.get(endpoint).status_code, 404)
            self.assertEqual(restored.get(endpoint + "/media?purpose=service").status_code, 404)
            control_audio = restored.get(
                f"/api/v1/recordings/{control}/media?purpose=service", headers={"Range": "bytes=0-15"}
            )
            self.assertEqual(control_audio.status_code, 206, control_audio.text)
            self.assertTrue(control_audio.content.startswith(b"RIFF"))
            receipt = restored.get(f"/api/v1/jobs/{job}")
            self.assertEqual(receipt.status_code, 200, receipt.text)
            actual = receipt.json()["data"]
            self.assertEqual((actual["status"], actual["resultRef"]), ("succeeded", target))
            actor = replace(owner, client=restored)
            repeated = self.erase(actor, endpoint, operation)
            self.assertEqual(repeated.status_code, 202, repeated.text)
            self.assertEqual(repeated.json()["data"]["deletionJobId"], job)
            self.assertEqual(self.erase(actor, endpoint, operation, "改动删除理由").status_code, 409)
        with connect(staged) as connection:
            self.assertFalse(connection.execute("PRAGMA foreign_key_check").fetchall())

    def test_replay_continues_failed_disposal_already_acknowledged_at_snapshot(self) -> None:
        with ExitStack() as service:
            with patch.object(self, "addCleanup", side_effect=service.callback):
                owner = self.registered_child()
            target = self.record(owner)
            media = storage_root(self.settings) / f"{target}.wav"
            original = media.stat()
            os.utime(media, ns=(original.st_atime_ns, original.st_mtime_ns + 5_000_000_000))
            endpoint = f"/api/v1/recordings/{target}"
            accepted = self.erase(owner, endpoint, str(uuid4()))
            self.assertEqual(accepted.status_code, 202, accepted.text)
            job_path = f"/api/v1/jobs/{accepted.json()['data']['deletionJobId']}"
            failed = owner.client.get(job_path).json()["data"]
            self.assertEqual(failed["status"], "failed")
            self.assertTrue(media.is_file())
        os.utime(media, ns=(original.st_atime_ns, original.st_mtime_ns))
        stage = self.root / "interrupted"
        snapshot(self.settings, stage)
        staged = replace(self.settings, database_path=stage / self.settings.database_path.name)
        recovered_media = storage_root(staged) / media.name
        self.assertTrue(recovered_media.is_file())

        self.assertEqual(replay(staged, clock=lambda: self.now), 1)
        self.assertFalse(recovered_media.exists())
        self.settings = staged
        with self.client() as restored:
            restored.cookies.update(owner.client.cookies)
            receipt = restored.get(job_path)
            self.assertEqual(receipt.status_code, 200, receipt.text)
            actual = receipt.json()["data"]
            self.assertEqual((actual["status"], actual["resultRef"], actual["errorCode"]), ("succeeded", target, None))
