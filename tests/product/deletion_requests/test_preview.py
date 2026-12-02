from tests.product.expression_exports.support import EXPORTS, ExportCase
from tests.product.expression_sessions.support import ExpressionCase, path
from tests.product.recordings.support import RecordingCase

PREVIEW = "/api/v1/deletion-requests/preview"


class DeletionPreviewTests(ExportCase):
    def test_preview_reads_only_the_selected_child_and_changes_no_data(self) -> None:
        owner = self.registered_child()
        outsider = self.registered_child()
        record = self.save_expression(owner, "我想喝水。")
        self.save_expression(outsider, "另一位儿童的文字。")
        modified = owner.client.patch(
            f"/api/v1/expression-records/{record}",
            json={"expectedRevision": 1, "confirmedText": "我想喝温水。"},
            headers=owner.headers(),
        )
        self.assertEqual(modified.status_code, 200, modified.text)
        export = self.submit(owner.client, owner)
        self.assertEqual(self.terminal(owner.client, export).json()["data"]["status"], "completed")

        request = {"childId": owner.child.child_id, "resourceTypes": ["expression_records"]}
        no_csrf = owner.client.post(PREVIEW, json=request)
        self.assertEqual(no_csrf.status_code, 403, no_csrf.text)
        denied = outsider.client.post(PREVIEW, json=request, headers=outsider.headers())
        self.assertEqual(denied.status_code, 404, denied.text)
        response = owner.client.post(PREVIEW, json=request, headers=owner.headers())
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["childId"], owner.child.child_id)
        self.assertEqual(data["resourceTypes"], ["expression_records"])
        inventory = {entry["resource"]: entry["count"] for entry in data["impactSummary"]["inventory"]}
        self.assertEqual(inventory["expression_records"], 1)
        self.assertEqual(inventory["expression_record_versions"], 2)
        self.assertEqual(inventory["expression_sessions"], 1)
        self.assertEqual(inventory["expression_export_files"], 1)
        self.assertIn("retention_policy", data["impactSummary"]["pendingReview"])
        self.assertNotIn("温水", response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(owner.client.get(f"{EXPORTS}/{export}/download").status_code, 200)
        self.assertEqual(owner.client.get(f"/api/v1/expression-records/{record}").status_code, 200)


class RecordingImpactTests(RecordingCase, ExpressionCase):
    def test_recording_preview_finds_its_draft_and_a_primary_guardian_can_read_it_after_archive(self) -> None:
        child = self.owner.child.child_id
        self.another_child(self.owner)
        audio = self.stage()
        draft = self.created(
            self.owner,
            {"source": "audio", "sceneId": str(self.daily(self.owner).scene_id), "recordingId": audio.recording_id},
        )
        request = {"childId": child, "resourceTypes": ["recordings"]}
        before = self.owner.client.post(PREVIEW, json=request, headers=self.owner.headers())
        self.assertEqual(before.status_code, 200, before.text)
        summary = before.json()["data"]["impactSummary"]
        self.assertEqual(
            summary["inventory"],
            [
                {"resource": "expression_sessions", "count": 1},
                {"resource": "recording_entries", "count": 1},
                {"resource": "recording_uploads", "count": 0},
            ],
        )
        self.assertEqual(self.owner.client.get(f"{path(child)}/{draft.session_id}").status_code, 200)

        archived = self.owner.client.post(
            f"/api/v1/children/{child}/archive",
            json={"reason": "测试归档后的资料清单", "expectedRevision": self.owner.child.revision},
            headers=self.owner.headers(),
        )
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertIn(self.owner.client.get(f"{path(child)}/{draft.session_id}").status_code, (403, 404))
        self.assertIn(
            self.owner.client.get(f"/api/v1/children/{child}/grant-management-context").status_code, (403, 404)
        )
        after = self.owner.client.post(PREVIEW, json=request, headers=self.owner.headers())
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(after.json()["data"]["impactSummary"], summary)
