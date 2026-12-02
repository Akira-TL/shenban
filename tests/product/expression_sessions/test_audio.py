from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.recordings.files import storage_root
from tests.product.expression_sessions.support import ExpressionBody, ExpressionCase, operation, path
from tests.product.recordings.support import RecordingCase


class ExpressionAudioTests(RecordingCase, ExpressionCase):
    include_model_improvement = True

    def test_existing_expression_backfills_its_original_recording_relation(self) -> None:
        source = self.stage()
        body = ExpressionBody(
            source="audio", sceneId=str(self.daily(self.owner).scene_id), recordingId=source.recording_id
        )
        created = self.created(self.owner, body)
        link = (str(created.session_id), source.recording_id)
        query = "SELECT session_id, recording_id FROM product_expression_recording_sources"
        with connect(self.settings) as connection:
            self.assertEqual(connection.execute(query).fetchall(), [link])
            connection.execute("DROP TABLE product_expression_recording_sources")
        with self.client(), connect(self.settings) as connection:
            self.assertEqual(connection.execute(query).fetchall(), [link])
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_ready_recording_is_submitted_without_transcription_and_expiry_blocks_reads_and_replay(self) -> None:
        source = self.stage()
        scene = self.daily(self.owner)
        body = ExpressionBody(source="audio", sceneId=str(scene.scene_id), recordingId=source.recording_id)
        key = str(uuid4())
        first = self.created(self.owner, body, key)
        self.assertEqual(
            (first.source, first.status, first.recording_id), ("audio", "submitted", UUID(source.recording_id))
        )
        self.assertIsNone(first.source_text)
        self.assertIsNone(first.raw_text)
        self.assertIsNone(first.edit_draft)
        self.assertEqual((first.candidates, first.confirmed_text, first.confirmed_revision), ((), None, None))
        if first.recording_snapshot is None:
            self.fail("音频会话缺少来源录音快照")
        self.assertEqual(
            (first.recording_snapshot.duration_ms, first.recording_snapshot.revision), (1000, source.revision)
        )
        self.assertEqual(self.created(self.owner, body, key), first)
        self.now = source.retention_until
        self.assertIn(self.post(self.owner, body, key).status_code, (403, 404, 410))
        self.assertIn(self.owner.client.get(operation(self.owner.child.child_id, key)).status_code, (403, 404, 410))
        current = self.owner.client.get(f"{path(self.owner.child.child_id)}/{first.session_id}")
        self.assertIn(current.status_code, (403, 404, 410))

    def test_wrong_child_wrong_purpose_unknown_id_and_missing_file_do_not_create_sessions(self) -> None:
        source = self.stage()
        other_purpose = self.stage(self.stage_request("model_improvement"))
        sibling = self.another_child(self.owner)
        scene_id = str(self.daily(self.owner).scene_id)
        for fixture, rec_id in (
            (sibling, source.recording_id),
            (self.owner, other_purpose.recording_id),
            (self.owner, str(uuid4())),
        ):
            key = str(uuid4())
            rejected = self.post(fixture, ExpressionBody(source="audio", sceneId=scene_id, recordingId=rec_id), key)
            self.assertEqual(rejected.status_code, 404)
            self.assertEqual(fixture.client.get(operation(fixture.child.child_id, key)).status_code, 404)
        (storage_root(self.settings) / f"{source.recording_id}.wav").unlink()
        missing_key = str(uuid4())
        unavailable = self.post(
            self.owner, ExpressionBody(source="audio", sceneId=scene_id, recordingId=source.recording_id), missing_key
        )
        self.assertEqual(unavailable.status_code, 404)
        self.assertEqual(self.owner.client.get(operation(self.owner.child.child_id, missing_key)).status_code, 404)

    def test_original_audio_operation_is_denied_when_service_consent_is_revoked(self) -> None:
        source = self.stage()
        body = ExpressionBody(
            source="audio", sceneId=str(self.daily(self.owner).scene_id), recordingId=source.recording_id
        )
        key = str(uuid4())
        self.created(self.owner, body, key)
        self.assertEqual(self.revoke_service(self.owner).status_code, 200)
        self.assertEqual(self.post(self.owner, body, key).status_code, 403)
        self.assertEqual(self.owner.client.get(operation(self.owner.child.child_id, key)).status_code, 403)
