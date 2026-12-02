from dataclasses import replace
from pathlib import Path
from uuid import UUID

from shenban.product.database import connect
from shenban.product.identity import issue_credential
from shenban.product.recovery.replay import replay
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.scenes.support import SceneTestCase
from tests.product.support import ChildFixture


class PlanErasureTests(SceneTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.settings = replace(self.settings, erasure_ledger_path=self.root / "ledger.sqlite3")

    def draft(self, owner: ChildFixture, goal: str) -> str:
        created = owner.client.post(
            f"/api/v1/children/{owner.child.child_id}/plans",
            json={
                "goal": goal,
                "startDate": "2026-12-02",
                "endDate": "2026-12-31",
                "timezone": "Asia/Shanghai",
                "tasks": [],
            },
            headers=owner.headers(),
        )
        self.assertEqual(created.status_code, 201, created.text)
        return str(created.json()["data"]["planVersionId"])

    def identifiers(self, selection: Path) -> tuple[tuple[str, ...], ...]:
        settings = replace(self.settings, database_path=selection)
        with connect(settings) as connection:
            return tuple(
                tuple(
                    row[0]
                    for row in connection.execute(f"SELECT plan_version_id FROM {table} ORDER BY plan_version_id")
                )
                for table in ("product_plan_versions", "product_plan_draft_history", "product_plan_draft_operations")
            )

    def test_whole_child_deletion_reports_and_replays_plan_erasure(self) -> None:
        owner = self.registered_child()
        sibling = self.another_child(owner)
        erased = self.draft(owner, "仅属于目标儿童的合成计划")
        retained = self.draft(sibling, "对照儿童的合成计划")
        backup_dir = self.root / "old"
        backup_dir.mkdir(mode=0o700)
        staged = replace(self.settings, database_path=backup_dir / "state.sqlite3")
        with connect(self.settings) as source, connect(staged) as destination:
            source.backup(destination)
        for table in self.identifiers(staged.database_path):
            self.assertIn(erased, table)
        body = {"childId": owner.child.child_id, "resourceTypes": ["child_profile"]}
        preview = owner.client.post(f"{REQUESTS}/preview", json=body, headers=owner.headers())
        self.assertEqual(preview.status_code, 200, preview.text)
        inventory = preview.json()["data"]["impactSummary"]["inventory"]
        self.assertIn({"resource": "training_plan_versions", "count": 1}, inventory)
        credential = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now).credential
        checked = owner.client.post(
            f"{REQUESTS}/verification", json={**body, "credential": credential}, headers=owner.headers()
        )
        self.assertEqual(checked.status_code, 201, checked.text)
        queued = owner.client.post(
            REQUESTS,
            json={
                **body,
                "reason": "验证训练计划随整档处置",
                "guardianProofRef": checked.json()["data"]["guardianProofRef"],
            },
            headers=owner.headers(),
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        job_id = UUID(queued.json()["data"]["job"]["jobId"])
        self.assertEqual(wait_for_deletion(self, owner, job_id).status, "succeeded")
        self.assertEqual(self.identifiers(self.settings.database_path), ((retained,),) * 3)

        self.assertEqual(replay(staged, clock=lambda: self.now), 1)
        self.assertEqual(self.identifiers(staged.database_path), ((retained,),) * 3)
