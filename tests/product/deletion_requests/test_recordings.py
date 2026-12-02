import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from shenban.product.recordings.files import storage_root
from tests.product.deletion_requests.support import submit_recordings, wait_for_deletion
from tests.product.expression_sessions.support import ExpressionCase, path
from tests.product.recording_uploads.support import UploadCase
from tests.product.recordings.support import RecordingCase


class RecordingDeletionTests(RecordingCase, ExpressionCase):
    def test_recording_scope_purges_actual_audio_and_linked_draft_but_not_unrelated_text(self) -> None:
        recording = self.stage()
        child = self.owner.child.child_id
        scene = str(self.daily(self.owner).scene_id)
        linked = self.created(self.owner, {"source": "audio", "sceneId": scene, "recordingId": recording.recording_id})
        unrelated = self.created(self.owner, {"source": "text", "sceneId": scene, "text": "保留这条独立文字。"})
        media = f"/api/v1/recordings/{recording.recording_id}/media?purpose=service"
        resource = storage_root(self.settings) / f"{recording.recording_id}.wav"
        self.assertEqual(self.owner.client.get(media).status_code, 200)
        self.assertTrue(resource.is_file())

        job = submit_recordings(self, self.owner, self.settings, self.now)
        self.assertEqual(job.status, "queued")
        self.assertIn(self.owner.client.get(media).status_code, (403, 404, 410))
        self.assertEqual(self.owner.client.get(f"{path(child)}/{linked.session_id}").status_code, 404)
        self.assertEqual(self.owner.client.get(f"{path(child)}/{unrelated.session_id}").status_code, 200)

        finished = wait_for_deletion(self, self.owner, job.job_id)
        self.assertEqual(finished.status, "succeeded", finished.error_code)
        assert finished.result is not None
        self.assertEqual(finished.result.recordings, 1)
        self.assertEqual(finished.result.expression_sessions, 1)
        self.assertFalse(resource.exists())

    def test_file_identity_failure_keeps_the_failed_file_and_reports_prior_disposal(self) -> None:
        recordings = sorted((self.stage(), self.stage()), key=lambda row: row.recording_id)
        before, inconsistent = [storage_root(self.settings) / f"{row.recording_id}.wav" for row in recordings]
        identity = inconsistent.stat()
        os.utime(inconsistent, ns=(identity.st_atime_ns, identity.st_mtime_ns + 1_000_000_000))

        accepted = submit_recordings(self, self.owner, self.settings, self.now)
        current = wait_for_deletion(self, self.owner, accepted.job_id)
        self.assertEqual(current.status, "failed")
        self.assertIsNone(current.result)
        assert current.media_disposition is not None
        self.assertEqual((current.media_disposition.recordings, current.media_disposition.recordings_disposed), (2, 1))
        self.assertFalse(before.exists())
        self.assertTrue(inconsistent.exists())
        for recording in recordings:
            route = f"/api/v1/recordings/{recording.recording_id}/media?purpose=service"
            self.assertIn(self.owner.client.get(route).status_code, (403, 404, 410))


class UploadDeletionTests(UploadCase):
    def test_deletion_cancels_running_upload_and_erases_its_staged_bytes(self) -> None:
        self.approve()
        body = self.request(self.payload)
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        self.assertEqual(self.count("recording_upload_objects"), 1)
        entered, release = Event(), Event()

        def hold() -> None:
            entered.set()
            release.wait(8)

        self.peer.after_receive = hold
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(self.complete, upload, body)
            try:
                self.assertTrue(entered.wait(6))
                deletion = submit_recordings(self, self.guardian, self.settings, self.now)
                self.assertEqual(self.count("recording_upload_objects"), 0)
                self.assertIn(self.put(upload, self.payload).status_code, (404, 409, 410))
            finally:
                release.set()
            identifier = pending.result(timeout=10)

        processing = self.job(identifier)
        self.assertEqual((processing.status, processing.result_ref), ("cancelled", None))
        finished = wait_for_deletion(self, self.guardian, deletion.job_id)
        self.assertEqual(finished.status, "succeeded", finished.error_code)
        assert finished.result is not None and finished.media_disposition is not None
        self.assertEqual(finished.result.recording_uploads, 1)
        self.assertEqual(finished.media_disposition.uploads_disposed, 1)
        self.assertEqual(self.count("product_recordings"), 0)
        self.assertEqual(self.count("recording_publish_intents"), 0)
