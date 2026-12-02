from uuid import uuid4

from shenban.product.database import connect
from shenban.product.recording_uploads.models import DeletionAccepted, RecordingDeletionJob
from shenban.product.recordings.files import storage_root
from shenban.product.responses import ApiReply

from .support import UploadCase


class DeletionTests(UploadCase):
    def test_active_expression_blocks_ordinary_source_recording_deletion(self) -> None:
        body = self.request(self.payload)
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        identifier = self.job(self.complete(upload, body)).result_ref
        assert identifier is not None
        child_path = "/api/v1/children/" + self.guardian.child.child_id
        scenes = self.device.get(child_path + "/scenes")
        self.assertEqual(scenes.status_code, 200)
        scene = scenes.json()["data"][0]["sceneId"]
        created = self.device.post(
            child_path + "/expression-sessions",
            json={"source": "audio", "sceneId": scene, "recordingId": identifier},
            headers=self.headers(),
        )
        self.assertEqual(created.status_code, 201, created.text)
        path = f"/api/v1/recordings/{identifier}"
        removed = self.device.request(
            "DELETE",
            path,
            json={"reason": "本机采集测试结束", "expectedRevision": 1},
            headers=self.headers(),
        )
        self.assertEqual(removed.status_code, 409, removed.text)
        self.assertEqual(self.device.get(path + "/media?purpose=service").status_code, 200)
        self.assertEqual(self.count("recording_deletion_jobs"), 0)

    def test_confirmed_recording_deletion_checks_references_and_removes_only_registered_file(self) -> None:
        body = self.request(self.payload)
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, self.payload).status_code, 204)
        current = self.job(self.complete(upload, body))
        identifier = current.result_ref
        assert identifier is not None
        file = storage_root(self.settings) / f"{identifier}.wav"
        self.assertTrue(file.is_file())
        path = f"/api/v1/recordings/{identifier}"
        headers = self.headers()
        removal = {"reason": "撤回受控测试录音", "expectedRevision": 1}
        other = self.registered_child()
        denied = other.client.request("DELETE", path, json=removal, headers=other.headers())
        self.assertIn(denied.status_code, (403, 404))
        stale = self.device.request("DELETE", path, json={**removal, "expectedRevision": 2}, headers=headers)
        self.assertEqual(stale.status_code, 409)
        with connect(self.settings) as connection:
            connection.execute(
                "CREATE TABLE controlled_sample_reference (sample_id TEXT PRIMARY KEY, "
                "source TEXT NOT NULL REFERENCES product_recordings(recording_id))"
            )
            connection.execute("INSERT INTO controlled_sample_reference VALUES (?,?)", (str(uuid4()), identifier))
        used = self.device.request("DELETE", path, json=removal, headers=headers)
        self.assertEqual(used.status_code, 409, used.text)
        self.assertTrue(file.is_file())
        self.assertEqual(self.device.get(path).status_code, 200)
        with connect(self.settings) as connection:
            connection.execute("DELETE FROM controlled_sample_reference WHERE source=?", (identifier,))
        response = self.device.request("DELETE", path, json=removal, headers=headers)
        self.assertEqual(response.status_code, 202, response.text)
        job_id = ApiReply[DeletionAccepted].model_validate_json(response.content).data.deletion_job_id
        self.assertFalse(file.exists())
        self.assertNotEqual(self.device.get(path + "/media?purpose=service").status_code, 200)
        job = self.device.get(f"/api/v1/jobs/{job_id}")
        result = ApiReply[RecordingDeletionJob].model_validate_json(job.content).data
        self.assertEqual(
            (result.kind, result.input_snapshot.action, result.status, result.result_ref),
            ("deletion", "recording_deletion", "succeeded", identifier),
        )
        self.assertEqual(result.input_snapshot.consent_ids, (str(body.consent_id),))
        replay = self.device.request("DELETE", path, json=removal, headers=headers)
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertEqual(ApiReply[DeletionAccepted].model_validate_json(replay.content).data.deletion_job_id, job_id)
        self.assertEqual(self.count("recording_deletion_jobs"), 1)
        self.assertEqual(other.client.get(f"/api/v1/jobs/{job_id}").status_code, 404)
        altered = self.device.request("DELETE", path, json={**removal, "reason": "另一原因"}, headers=headers)
        self.assertEqual(altered.status_code, 409)
