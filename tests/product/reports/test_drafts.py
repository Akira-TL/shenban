from uuid import uuid4

from tests.product.reports.support import ReportCase


class ReportDraftTests(ReportCase):
    def test_report_draft_reads_the_completed_scores_and_never_accepts_a_different_source(self) -> None:
        draft_path = f"/api/v1/reports/{self.report_id}/draft"
        first = self.staff.client.get(draft_path, headers=self.org_headers)
        self.assertEqual(first.status_code, 200, first.text)
        initial = first.json()["data"]
        self.assertEqual(initial["assessmentId"], self.assessment_id)
        self.assertEqual(initial["scores"][0]["value"], 1.5)
        self.assertEqual(initial["scoreSource"]["scaleVersionId"], str(self.scale.scale_version_id))
        self.assertIsNone(initial["conclusion"])
        result = self.staff.client.get(
            f"/api/v1/children/{self.family.child.child_id}/reports", headers=self.org_headers
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([item["reportId"] for item in result.json()["data"]], [self.report_id])

        wrong = self.staff.client.patch(
            draft_path,
            json={"conclusion": "新的专业观察", "expectedRevision": 1, "scoresRef": str(uuid4())},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(wrong.status_code, 422, wrong.text)
        key = self.staff.headers(self.org_id)
        payload = {"conclusion": "  新的专业观察  ", "expectedRevision": 1, "scoresRef": self.assessment_id}
        changed = self.staff.client.patch(draft_path, json=payload, headers=key)
        self.assertEqual(changed.status_code, 200, changed.text)
        report = changed.json()["data"]
        self.assertEqual(report["conclusion"], "新的专业观察")
        self.assertEqual(report["revision"], 2)
        self.assertEqual(report["scores"], initial["scores"])
        replay = self.staff.client.patch(draft_path, json=payload, headers=key)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["data"], report)
        caregiver = self.family.client.get(f"/api/v1/report-versions/{report['reportVersionId']}")
        self.assertEqual(caregiver.status_code, 404, caregiver.text)
