import shutil
import unittest
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from httpx import Response

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.expression_exports import worker
from shenban.product.expression_exports.repository import ExportJob
from shenban.product.expression_records.deletion import RecordRemovalAccepted, RecordRemovalJob
from shenban.product.responses import ApiReply
from tests.product.expression_exports.support import EXPORTS, ExportCase
from tests.product.expression_sessions.support import operation, path
from tests.product.support import ChildFixture


def record_path(identifier: str) -> str:
    return f"/api/v1/expression-records/{identifier}"


class RecordRemovalTests(ExportCase):
    def remove(self, owner: ChildFixture, identifier: str, revision: int = 1, key: str | None = None) -> Response:
        response: Response = owner.client.request(
            "DELETE",
            record_path(identifier),
            json={"reason": " 核对后删除这条表达 ", "expectedRevision": revision},
            headers=owner.headers(key),
        )
        return response

    def receipt(self, owner: ChildFixture, response: Response) -> RecordRemovalJob:
        self.assertEqual(response.status_code, 202, response.text)
        identifier = ApiReply[RecordRemovalAccepted].model_validate_json(response.content).data.deletion_job_id
        returned = owner.client.get(f"/api/v1/jobs/{identifier}")
        self.assertEqual(returned.status_code, 200, returned.text)
        job = ApiReply[RecordRemovalJob].model_validate_json(returned.content)
        self.assertEqual((job.meta.revision, job.meta.operation_id), (1, None))
        return job.data

    def test_removal_requires_current_version_and_does_not_repeat_after_lost_receipt(self) -> None:
        owner = self.registered_child()
        outsider = self.registered_child()
        identifier = self.save_expression(owner, "我想先喝水。")
        endpoint = record_path(identifier)
        self.assertIn(self.remove(outsider, identifier).status_code, (403, 404))
        no_csrf = owner.client.request(
            "DELETE",
            endpoint,
            json={"reason": "确认", "expectedRevision": 1},
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(no_csrf.status_code, 403, no_csrf.text)
        changed = owner.client.patch(
            endpoint, json={"expectedRevision": 1, "confirmedText": "我想先喝温水。"}, headers=owner.headers()
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        stale = self.remove(owner, identifier)
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["error"]["currentRevision"], 2)
        self.assertEqual(owner.client.get(endpoint).json()["data"]["revision"], 2)

        key = str(uuid4())
        removed = self.remove(owner, identifier, 2, key)
        job = self.receipt(owner, removed)
        self.assertEqual(removed.json()["meta"]["operationId"], key)
        self.assertEqual(str(job.result_ref), identifier)
        self.assertEqual(job.input_snapshot.expected_revision, 2)
        self.assertEqual(self.remove(owner, identifier, 2, key).json()["data"], removed.json()["data"])
        self.assertEqual(self.remove(owner, identifier, 1, key).json()["error"]["code"], "IDEMPOTENCY_MISMATCH")
        self.assertEqual(self.remove(owner, identifier, 2).status_code, 404)
        self.assertEqual(outsider.client.get(f"/api/v1/jobs/{job.job_id}").status_code, 404)
        self.assertEqual(owner.client.get(endpoint).status_code, 404)
        self.assertEqual(
            owner.client.get(f"/api/v1/children/{owner.child.child_id}/expression-records").json()["data"], []
        )

        with connect(self.settings) as connection:
            audit = connection.execute(
                "SELECT diff,request_id FROM product_audit_events WHERE resource_id=? "
                "AND action='expression_record.removed'",
                (identifier,),
            ).fetchall()
            stored = connection.execute(
                "SELECT confirmed_text FROM product_expression_record_versions WHERE record_id=? ORDER BY revision",
                (identifier,),
            ).fetchall()
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0][1], removed.headers["X-Request-ID"])
        self.assertNotIn("核对后删除", audit[0][0])
        self.assertNotIn("温水", audit[0][0])
        self.assertEqual(stored, [("我想先喝水。",), ("我想先喝温水。",)])

    def test_only_generated_attachments_containing_the_removed_record_expire(self) -> None:
        owner = self.registered_child()
        removed = self.save_expression(owner, "今天休息。")
        retained = self.save_expression(owner, "今天继续练习。")
        changed = owner.client.patch(
            record_path(retained), json={"expectedRevision": 1, "category": "training"}, headers=owner.headers()
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        all_records = self.submit(owner.client, owner)
        self.assertEqual(self.terminal(owner.client, all_records).json()["data"]["status"], "completed")
        only_training = self.body(owner)
        only_training["filters"] = {"category": "training"}
        retained_export = self.submit(owner.client, owner, only_training)
        self.assertEqual(self.terminal(owner.client, retained_export).json()["data"]["status"], "completed")

        result = self.receipt(owner, self.remove(owner, removed))
        self.assertEqual(result.invalidated_exports, 1)
        denied = owner.client.get(f"{EXPORTS}/{all_records}/download")
        self.assertEqual(denied.status_code, 410, denied.text)
        state = owner.client.get(f"{EXPORTS}/{all_records}").json()["data"]
        self.assertEqual((state["status"], state["fileRef"]), ("expired", None))
        for scope in (retained_export, self.submit(owner.client, owner)):
            self.assertEqual(self.terminal(owner.client, scope).json()["data"]["status"], "completed")
            download = owner.client.get(f"{EXPORTS}/{scope}/download")
            self.assertEqual(download.status_code, 200, download.text)
            self.assertEqual([row["recordId"] for row in download.json()["records"]], [retained])

    def test_mid_generation_removal_rebuilds_from_the_current_scope(self) -> None:
        owner = self.registered_child()
        record = self.save_expression(owner, "这条在生成期间删除。")
        harvesting_done, release = Event(), Event()
        generate = worker.generate

        def hold_first_read(access: ProductAccess, job: ExportJob) -> bytes:
            payload = generate(access, job)
            if not harvesting_done.is_set():
                harvesting_done.set()
                if not release.wait(5):
                    raise OSError("未能完成并发删除测试")
            return payload

        with patch.object(worker, "generate", side_effect=hold_first_read):
            export = self.submit(owner.client, owner)
            try:
                self.assertTrue(harvesting_done.wait(4))
                ready = self.receipt(owner, self.remove(owner, record))
                self.assertEqual(ready.invalidated_exports, 0)
            finally:
                release.set()
            self.assertEqual(self.terminal(owner.client, export).json()["data"]["status"], "completed")
        download = owner.client.get(f"{EXPORTS}/{export}/download")
        self.assertEqual(download.status_code, 200, download.text)
        self.assertEqual(download.json()["records"], [])
        with connect(self.settings) as connection:
            effects = connection.execute(
                "SELECT action FROM product_audit_events WHERE resource_id=? AND action='expression_export.queued'",
                (export,),
            ).fetchall()
        self.assertEqual(effects, [("expression_export.queued",)])

    @unittest.skipUnless(shutil.which("espeak-ng"), "本机未安装普通话预设引擎")
    def test_removal_stops_old_session_recovery_and_playback(self) -> None:
        owner = self.registered_child()
        key = str(uuid4())
        child = owner.child.child_id
        source = self.created(
            owner, {"source": "text", "sceneId": str(self.daily(owner).scene_id), "text": "我想休息一会儿。"}, key
        )
        origin = f"/api/v1/expression-sessions/{source.session_id}"
        confirmed = owner.client.post(
            origin + "/confirm",
            json={"confirmedText": "我想休息一会儿。", "expectedRevision": source.revision},
            headers=owner.headers(),
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        saved = confirmed.json()["data"]
        presets = owner.client.get(f"/api/v1/children/{child}/voices", params={"includePersonal": "false"})
        voice = presets.json()["data"]["voices"][0]
        playback = owner.client.post(
            origin + "/playbacks",
            json={
                "target": "phone",
                "confirmedRevision": saved["confirmedRevision"],
                "voiceId": voice["voiceId"],
                "voiceVersion": voice["versionId"],
            },
            headers=owner.headers(),
        )
        self.assertEqual(playback.status_code, 202, playback.text)
        audio = playback.json()["data"]["audioUrl"]
        self.assertEqual(owner.client.get(audio).status_code, 200)
        self.receipt(owner, self.remove(owner, saved["recordId"]))
        for endpoint in (audio, f"{path(child)}/{source.session_id}", operation(child, key)):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(owner.client.get(endpoint).status_code, 404)
