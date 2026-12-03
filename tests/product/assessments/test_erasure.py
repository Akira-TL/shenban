from dataclasses import replace
from functools import cached_property
from uuid import UUID

from fastapi import FastAPI
from httpx import Response

from shenban.product.database import ProductSettings, connect
from shenban.product.deletion_requests.models import DeletionPreview, ImpactEntry, PreviewRequest
from shenban.product.identity import issue_credential
from shenban.product.recovery.replay import replay
from shenban.product.responses import ApiReply
from tests.product.assessments.support import ASSESSMENTS, AssessmentCase
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.support import ChildFixture


class AssessmentErasureTests(AssessmentCase):
    @cached_property
    def application(self) -> FastAPI:
        self.settings = replace(self.settings, erasure_ledger_path=self.root / "ledger.sqlite3")
        return super().application

    def proof(self, scope: PreviewRequest) -> str:
        credential = issue_credential(self.settings, self.family.actor_id, clock=lambda: self.now).credential
        result = self.family.client.post(
            f"{REQUESTS}/verification",
            json={**scope.model_dump(mode="json", by_alias=True), "credential": credential},
            headers=self.family.headers(),
        )
        self.assertEqual(result.status_code, 201, result.text)
        return str(result.json()["data"]["guardianProofRef"])

    def delete(self, scope: PreviewRequest, proof: str) -> Response:
        response: Response = self.family.client.post(
            REQUESTS,
            json={
                **scope.model_dump(mode="json", by_alias=True),
                "reason": "核对评估任务的整档处置",
                "guardianProofRef": proof,
            },
            headers=self.family.headers(),
        )
        return response

    def assert_only_sibling(self, settings: ProductSettings, child_id: str, assessment_id: str) -> None:
        with connect(settings) as connection:
            records = connection.execute("SELECT child_id,assessment_id FROM product_assessments").fetchall()
            receipts = connection.execute("SELECT child_id,assessment_id FROM product_assessment_operations").fetchall()
            answers = connection.execute("SELECT assessment_id FROM product_assessment_answers").fetchall()
            finished = connection.execute("SELECT assessment_id FROM product_assessment_completions").fetchall()
        self.assertEqual(records, [(child_id, assessment_id)])
        self.assertEqual(receipts, [(child_id, assessment_id)])
        self.assertEqual(answers, [])
        self.assertEqual(finished, [])

    def test_deletion_rejects_an_old_confirmation_and_cleans_assessment_tasks_from_the_old_backup(self) -> None:
        sibling = self.sibling(self.family)
        sibling_guardian = ChildFixture(self.family.client, self.family.actor_id, self.family.csrf, sibling)
        self.grant_assessment()
        self.grant_assessment(sibling_guardian)
        scale = self.demonstration()
        target = self.create_task(scale)
        preserved = self.create_task(scale, sibling.child_id)
        scope = PreviewRequest(child_id=UUID(self.family.child.child_id), resource_types=("child_profile",))
        preview = self.family.client.post(
            f"{REQUESTS}/preview", json=scope.model_dump(mode="json", by_alias=True), headers=self.family.headers()
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        inventory = ApiReply[DeletionPreview].model_validate_json(preview.content).data.impact_summary.inventory
        self.assertIn(ImpactEntry(resource="assessment_tasks", count=1), inventory)

        outdated = self.proof(scope)
        started = self.staff.client.post(
            f"{ASSESSMENTS}/{target}/transition",
            json={"action": "start", "expectedRevision": 1},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(started.status_code, 200, started.text)
        denied = self.delete(scope, outdated)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["error"]["code"], "DELETION_PROOF_INVALID")
        for revision, question in enumerate(scale.questions, start=2):
            answer = self.staff.client.put(
                f"{ASSESSMENTS}/{target}/answers/{question.question_id}",
                json={"observation": "验证处置范围的合成观察", "expectedRevision": revision, "advance": True},
                headers=self.staff.headers(self.org_id),
            )
            self.assertEqual(answer.status_code, 200, answer.text)
        completed = self.staff.client.post(
            f"{ASSESSMENTS}/{target}/complete",
            json={"expectedRevision": len(scale.questions) + 2},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        directory = self.root / "backup"
        directory.mkdir(mode=0o700)
        staged = replace(self.settings, database_path=directory / "state.sqlite3")
        with connect(self.settings) as source, connect(staged) as destination:
            source.backup(destination)
        with connect(staged) as connection:
            self.assertEqual(
                connection.execute("SELECT assessment_id FROM product_assessment_completions").fetchall(), [(target,)]
            )

        result = self.delete(scope, self.proof(scope))
        self.assertEqual(result.status_code, 202, result.text)
        blocked = self.staff.client.get(f"{ASSESSMENTS}/{target}", headers=self.org_headers)
        self.assertIn(blocked.status_code, (403, 404), blocked.text)
        job_id = UUID(result.json()["data"]["job"]["jobId"])
        self.assertEqual(wait_for_deletion(self, self.family, job_id).status, "succeeded")
        self.assert_only_sibling(self.settings, sibling.child_id, preserved)
        self.assertEqual(replay(staged, clock=lambda: self.now), 1)
        self.assert_only_sibling(staged, sibling.child_id, preserved)
        allowed = self.staff.client.get(f"{ASSESSMENTS}/{preserved}", headers=self.org_headers)
        self.assertEqual(allowed.status_code, 200, allowed.text)
