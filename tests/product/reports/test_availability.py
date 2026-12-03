from contextlib import nullcontext
from uuid import uuid4

from fastapi.testclient import TestClient

from tests.product.assessments.support import ASSESSMENTS, AssessmentCase


class ReportAvailabilityTests(AssessmentCase):
    def client(self) -> TestClient:
        self.application.router.lifespan_context = lambda _: nullcontext()
        return super().client()

    def test_guardian_sees_no_report_for_a_completed_unscored_assessment(self) -> None:
        self.grant_assessment()
        scale = self.demonstration()
        assessment_id = self.create_task(scale)
        task_path = f"{ASSESSMENTS}/{assessment_id}"
        started = self.staff.client.post(
            f"{task_path}/transition",
            json={"action": "start", "expectedRevision": 1},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(started.status_code, 200, started.text)
        for revision, question in enumerate(scale.questions, start=2):
            response = self.staff.client.put(
                f"{task_path}/answers/{question.question_id}",
                json={"advance": True, "observation": "仅供本机工程验证", "expectedRevision": revision},
                headers=self.staff.headers(self.org_id),
            )
            self.assertEqual(response.status_code, 200, response.text)
        finished = self.staff.client.post(
            f"{task_path}/complete",
            json={"expectedRevision": 2 + len(scale.questions)},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(finished.status_code, 200, finished.text)
        self.assertIsNone(finished.json()["data"]["reportDraftId"])

        reports = self.family.client.get(f"/api/v1/children/{self.family.child.child_id}/reports")
        self.assertEqual(reports.status_code, 200, reports.text)
        self.assertEqual(reports.json()["data"], [])
        hidden = self.family.client.get(f"/api/v1/report-versions/{uuid4()}")
        self.assertEqual(hidden.status_code, 404, hidden.text)
