from uuid import uuid4

from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.recordings.files import storage_root

from .support import RecordingCase


class RecordingFileBoundaryTests(RecordingCase):
    def test_controlled_missing_recording_store_is_a_safe_uncached_service_failure(self) -> None:
        recording = self.stage()
        with connect(self.settings) as connection:
            connection.execute("ALTER TABLE product_recordings RENAME TO controlled_unavailable_recordings")
        for path in (f"/api/v1/recordings/{recording.recording_id}", recording.media_path):
            response = self.owner.client.get(path)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers.get("cache-control"), "no-store")
            self.assertTrue(str(self.root) not in response.text)

    def test_symlink_input_and_parent_directory_never_register(self) -> None:
        original = self.input_path
        linked = self.root / "linked.wav"
        linked.symlink_to(original)
        self.input_path = linked
        with self.assertRaises(ProductError):
            self.stage()
        directory = self.root / "linked-parent"
        directory.symlink_to(self.root, target_is_directory=True)
        self.input_path = directory / original.name
        with self.assertRaises(ProductError):
            self.stage()

    def test_replaced_media_symlink_and_private_permissions_are_rejected(self) -> None:
        recording = self.stage()
        private = storage_root(self.settings) / f"{recording.recording_id}.wav"
        private.chmod(0o644)
        self.assertEqual(self.owner.client.get(recording.media_path).status_code, 404)
        private.chmod(0o600)
        private.unlink()
        private.symlink_to(self.input_path)
        self.assertEqual(self.owner.client.get(recording.media_path).status_code, 404)

    def test_controlled_deleted_tombstone_and_source_mismatch_are_denied(self) -> None:
        recording = self.stage()
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_recordings SET status = 'deleted', deleted_at = ?, revision = revision + 1 "
                "WHERE recording_id = ?",
                (self.now.timestamp(), recording.recording_id),
            )
        self.assertIn(self.owner.client.get(recording.media_path).status_code, (404, 410))
        other = self.stage()
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_children SET data_origin = 'real' WHERE child_id = ?",
                (self.owner.child.child_id,),
            )
        self.assertIn(self.owner.client.get(other.media_path).status_code, (403, 404))

    def test_public_upload_completion_and_delete_are_not_implemented_here(self) -> None:
        recording = self.stage()
        for path in ("/api/v1/recordings/uploads", f"/api/v1/recordings/uploads/{uuid4()}/complete"):
            self.assertIn(self.owner.client.post(path).status_code, (404, 405))
        self.assertEqual(self.owner.client.delete(f"/api/v1/recordings/{recording.recording_id}").status_code, 405)
