from contextlib import ExitStack
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.identity import issue_credential
from shenban.product.recordings.models import SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording
from shenban.product.recovery.ledger import RecoveryError
from shenban.product.recovery.replay import replay
from shenban.product.recovery.snapshot import snapshot
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.recordings.support import RecordingCase
from tests.product.scenes.support import SceneTestCase
from tests.product.support import ChildFixture
from tests.product.test_avatar_assets import jpeg_with_orientation_and_metadata


class OfflineSnapshotTests(SceneTestCase):
    def setUp(self) -> None:
        super().setUp()
        live = self.root / "service"
        live.mkdir(mode=0o700)
        self.settings = replace(
            self.settings,
            database_path=live / "state.sqlite3",
            erasure_ledger_path=self.root / "current-ledger.sqlite3",
        )
        self.wave = self.root / "synthetic.wav"
        RecordingCase.write_wave(self.wave)

    def add_media(self, owner: ChildFixture) -> tuple[str, str]:
        recording = stage_synthetic_recording(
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
        )
        avatar = owner.client.post(
            "/api/v1/assets/avatar",
            data={"childId": owner.child.child_id},
            files={"file": ("portrait.jpg", jpeg_with_orientation_and_metadata(), "image/jpeg")},
            headers=owner.headers(),
        )
        self.assertEqual(avatar.status_code, 201, avatar.text)
        return recording.recording_id, str(avatar.json()["data"]["assetId"])

    def assert_files(self, source: Path, ids: tuple[str, str], *, exists: bool) -> None:
        recording, avatar = ids
        self.assertEqual((source / "recording-media" / f"{recording}.wav").is_file(), exists)
        self.assertEqual((source / "avatars" / f"{avatar}.webp").is_file(), exists)

    def request_whole_child(self, owner: ChildFixture) -> UUID:
        scope = {"childId": owner.child.child_id, "resourceTypes": ["child_profile"]}
        credential = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now).credential
        confirmed = owner.client.post(
            f"{REQUESTS}/verification", json={**scope, "credential": credential}, headers=owner.headers()
        )
        self.assertEqual(confirmed.status_code, 201, confirmed.text)
        accepted = owner.client.post(
            REQUESTS,
            json={**scope, "reason": "整档恢复演练", "guardianProofRef": confirmed.json()["data"]["guardianProofRef"]},
            headers=owner.headers(),
        )
        self.assertEqual(accepted.status_code, 202, accepted.text)
        return UUID(accepted.json()["data"]["job"]["jobId"])

    def test_replay_snapshot_of_media_copies_erases_one_child_and_keeps_the_other(self) -> None:
        restored = self.root / "backup"
        with ExitStack() as service:
            with patch.object(self, "addCleanup", side_effect=service.callback):
                owner = self.registered_child()
            sibling = self.another_child(owner)
            erased = self.add_media(owner)
            retained = self.add_media(sibling)
            with self.assertRaisesRegex(RecoveryError, "正在运行服务"):
                snapshot(self.settings, restored)
        self.assertFalse(restored.exists())
        original = self.settings
        with connect(original) as connection:
            connection.execute("UPDATE product_avatar_assets SET data_origin='real' WHERE asset_id=?", (retained[1],))
        with self.assertRaisesRegex(RecoveryError, "只处理合成资料"):
            snapshot(original, restored)
        self.assertFalse(restored.exists())
        with connect(original) as connection:
            connection.execute(
                "UPDATE product_avatar_assets SET data_origin='synthetic' WHERE asset_id=?", (retained[1],)
            )
        snapshot(original, restored)
        self.assert_files(restored, erased, exists=True)
        self.assert_files(restored, retained, exists=True)
        self.assertFalse((restored / "current-ledger.sqlite3").exists())
        staged = replace(original, database_path=restored / original.database_path.name)
        self.settings = staged
        with self.assertRaisesRegex(RecoveryError, "重放还未完成"):
            self.client()
        self.settings = original
        with self.client() as active:
            active.cookies.update(owner.client.cookies)
            primary = replace(owner, client=active)
            job = self.request_whole_child(primary)
            receipt = wait_for_deletion(self, primary, job)
            self.assertEqual(receipt.status, "succeeded", receipt.error_code)
        self.assert_files(original.database_path.parent, erased, exists=False)

        self.assertEqual(replay(staged, clock=lambda: self.now), 1)
        self.assert_files(restored, erased, exists=False)
        self.assert_files(restored, retained, exists=True)
        self.settings = staged
        with self.client() as client:
            client.cookies.update(owner.client.cookies)
            self.assertEqual(client.get(f"/api/v1/children/{owner.child.child_id}").status_code, 404)
            self.assertEqual(client.get(f"/api/v1/assets/avatar/{erased[1]}").status_code, 404)
            self.assertEqual(client.get(f"/api/v1/assets/avatar/{retained[1]}").headers["content-type"], "image/webp")
            media = client.get(
                f"/api/v1/recordings/{retained[0]}/media?purpose=service", headers={"Range": "bytes=0-15"}
            )
            self.assertEqual(media.status_code, 206, media.text)
            self.assertTrue(media.content.startswith(b"RIFF"))
            self.assertEqual(client.get(f"/api/v1/recordings/{erased[0]}/media?purpose=service").status_code, 404)
            result = client.get(f"{REQUESTS}/{job}").json()["data"]["job"]
            self.assertEqual(result["result"]["recordings"], 1)
            self.assertEqual(result["childDisposition"]["avatarAssetsDisposed"], 1)
        with connect(staged) as connection:
            self.assertFalse(connection.execute("PRAGMA foreign_key_check").fetchall())
