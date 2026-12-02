import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

from shenban.product.identity import issue_credential
from shenban.product.recovery.ledger import RecoveryError
from shenban.product.recovery.replay import replay
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.expression_exports.support import EXPORTS, ExportCase
from tests.product.expression_sessions.support import ExpressionBody, operation
from tests.product.support import ChildFixture


class RecoveryLedgerTests(ExportCase):
    def setUp(self) -> None:
        super().setUp()
        self.ledger = self.root / "erasure.sqlite3"
        self.settings = replace(self.settings, erasure_ledger_path=self.ledger)

    def proof(self, owner: ChildFixture) -> tuple[str, str]:
        issued = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now)
        confirmed = owner.client.post(
            REQUESTS + "/verification",
            json={
                "childId": owner.child.child_id,
                "resourceTypes": ["expression_records"],
                "credential": issued.credential,
            },
            headers=owner.headers(),
        )
        self.assertEqual(confirmed.status_code, 201, confirmed.text)
        return str(confirmed.json()["data"]["guardianProofRef"]), issued.credential

    def snapshot(self, destination: Path) -> None:
        with closing(sqlite3.connect(self.settings.database_path)) as source:
            with closing(sqlite3.connect(destination)) as backup:
                source.backup(backup)

    def test_acceptance_persists_exact_scope_in_the_separate_ledger(self) -> None:
        owner = self.registered_child()
        record = self.save_expression(owner, "隔离备份原文")
        proof, credential = self.proof(owner)
        body = {
            "childId": owner.child.child_id,
            "resourceTypes": ["expression_records"],
            "reason": "只供原申请处理的原因",
            "guardianProofRef": proof,
        }
        key = str(uuid4())
        accepted = owner.client.post(REQUESTS, json=body, headers=owner.headers(key))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job_id = accepted.json()["data"]["job"]["jobId"]
        repeated = owner.client.post(REQUESTS, json=body, headers=owner.headers(key))
        self.assertEqual(repeated.status_code, 202, repeated.text)
        self.assertEqual(repeated.json()["data"]["job"]["jobId"], job_id)
        self.assertTrue(self.ledger.is_file())
        with closing(sqlite3.connect(self.ledger)) as ledger:
            persisted = ledger.execute("SELECT event_id,command_json FROM erasure_events").fetchall()
        self.assertEqual(len(persisted), 1)
        self.assertEqual(persisted[0][0], job_id)
        self.assertIn(record, persisted[0][1])
        for content in (proof, credential, "隔离备份原文", "只供原申请处理的原因"):
            self.assertNotIn(content, persisted[0][1])

    def test_ledger_failure_rolls_back_acceptance_and_old_snapshot_cannot_start(self) -> None:
        owner = self.registered_child()
        record = self.save_expression(owner, "备份前表达原文")
        old_database = self.root / "backup.sqlite3"
        self.snapshot(old_database)
        proof, _ = self.proof(owner)
        body = {
            "childId": owner.child.child_id,
            "resourceTypes": ["expression_records"],
            "reason": "检查失败后的重试",
            "guardianProofRef": proof,
        }
        key = str(uuid4())
        with closing(sqlite3.connect(self.ledger)) as ledger, ledger:
            ledger.execute(
                "CREATE TRIGGER reject_new_event BEFORE INSERT ON erasure_events "
                "BEGIN SELECT RAISE(ABORT, 'unavailable'); END"
            )
        denied = owner.client.post(REQUESTS, json=body, headers=owner.headers(key))
        self.assertEqual(denied.status_code, 503, denied.text)
        with closing(sqlite3.connect(self.settings.database_path)) as product:
            self.assertEqual(product.execute("SELECT count(*) FROM product_data_deletion_jobs").fetchone(), (0,))
            self.assertEqual(product.execute("SELECT used_at FROM product_data_deletion_proofs").fetchone(), (None,))
            self.assertEqual(product.execute("SELECT applied_sequence FROM product_erasure_binding").fetchone(), (0,))
        with closing(sqlite3.connect(self.ledger)) as ledger, ledger:
            ledger.execute("DROP TRIGGER reject_new_event")
        accepted = owner.client.post(REQUESTS, json=body, headers=owner.headers(key))
        self.assertEqual(accepted.status_code, 202, accepted.text)

        self.settings = replace(self.settings, database_path=old_database)
        with self.assertRaisesRegex(RecoveryError, "先重放删除清单"):
            self.client()
        with closing(sqlite3.connect(old_database)) as backup:
            self.assertEqual(backup.execute("SELECT record_id FROM product_expression_records").fetchall(), [(record,)])
        self.settings = replace(self.settings, erasure_ledger_path=None)
        with self.assertRaisesRegex(RecoveryError, "独立的删除清单"):
            self.client()

    def test_replay_old_sqlite_snapshot_keeps_unrelated_data_and_recovers_from_erase_failure(self) -> None:
        owner = self.registered_child()
        sibling = self.another_child(owner)
        erased = self.save_expression(owner, "恢复后不可再次看到的表达")
        untouched = self.save_expression(sibling, "恢复后应仍可读取的表达")
        removed_path = f"/api/v1/expression-records/{erased}"
        retained_path = f"/api/v1/expression-records/{untouched}"
        export = self.submit(owner.client, owner)
        other_export = self.submit(sibling.client, sibling)
        self.terminal(owner.client, export)
        self.terminal(sibling.client, other_export)
        download = f"{EXPORTS}/{export}/download"
        another_download = f"{EXPORTS}/{other_export}/download"
        for path in (download, another_download, removed_path, retained_path):
            self.assertEqual(owner.client.get(path).status_code, 200)

        staged = self.root / "restore"
        staged.mkdir(mode=0o700)
        old_database = staged / "state.sqlite3"
        self.snapshot(old_database)
        old_database.chmod(0o600)
        proof, _ = self.proof(owner)
        accepted = owner.client.post(
            REQUESTS,
            json={
                "childId": owner.child.child_id,
                "resourceTypes": ["expression_records"],
                "reason": "核对旧备份不会复活已删表达",
                "guardianProofRef": proof,
            },
            headers=owner.headers(),
        )
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job = UUID(accepted.json()["data"]["job"]["jobId"])
        self.assertEqual(wait_for_deletion(self, owner, job).status, "succeeded")
        self.settings = replace(self.settings, database_path=old_database)
        with closing(sqlite3.connect(old_database)) as backup, backup:
            self.assertIsNotNone(
                backup.execute("SELECT 1 FROM product_expression_records WHERE record_id=?", (erased,)).fetchone()
            )
            backup.execute(
                "CREATE TRIGGER reject_restored_erasure BEFORE DELETE ON product_expression_record_versions "
                "BEGIN SELECT RAISE(ABORT, 'failure'); END"
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "failure"):
            replay(self.settings, clock=lambda: self.now)
        with self.assertRaisesRegex(RecoveryError, "先重放删除清单"):
            self.client()
        with closing(sqlite3.connect(old_database)) as backup, backup:
            self.assertEqual(backup.execute("SELECT applied_sequence FROM product_erasure_binding").fetchone(), (0,))
            backup.execute("DROP TRIGGER reject_restored_erasure")
        self.assertEqual(replay(self.settings, clock=lambda: self.now), 1)
        self.assertEqual(replay(self.settings, clock=lambda: self.now), 0)
        with self.client() as recovered:
            recovered.cookies.update(owner.client.cookies)
            self.assertEqual(recovered.get(removed_path).status_code, 404)
            self.assertEqual(recovered.get(download).status_code, 410)
            self.assertEqual(recovered.get(retained_path).status_code, 200)
            self.assertIn(untouched.encode(), recovered.get(another_download).content)
            receipt = recovered.get(f"{REQUESTS}/{job}")
            self.assertEqual(receipt.status_code, 200, receipt.text)
            result = receipt.json()["data"]["job"]["result"]
            self.assertEqual((result["expressionRecords"], result["expressionExports"]), (1, 1))
            with self.assertRaisesRegex(RecoveryError, "正在运行服务"):
                replay(self.settings, clock=lambda: self.now)

    def test_single_record_replay_restores_old_receipt_and_blocks_exact_record(self) -> None:
        owner = self.registered_child()
        text = "早期表达原文"
        draft_key = str(uuid4())
        draft_body = ExpressionBody(source="text", sceneId=str(self.daily(owner).scene_id), text=text)
        expression = self.created(owner, draft_body, draft_key)
        earlier = self.root / "before-confirmation"
        earlier.mkdir(mode=0o700)
        earlier_db = earlier / "state.sqlite3"
        self.snapshot(earlier_db)
        earlier_db.chmod(0o600)
        confirmed = owner.client.post(
            f"/api/v1/expression-sessions/{expression.session_id}/confirm",
            json={"confirmedText": text, "expectedRevision": 1},
            headers=owner.headers(),
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        record = confirmed.json()["data"]["recordId"]
        retained = self.save_expression(owner, "同一儿童的对照表达")
        record_path = f"/api/v1/expression-records/{record}"
        original = owner.client.get(record_path).json()["data"]
        session_path = f"/api/v1/children/{owner.child.child_id}/expression-sessions/{original['sessionId']}"
        export = self.submit(owner.client, owner)
        self.terminal(owner.client, export)
        download = f"{EXPORTS}/{export}/download"
        self.assertEqual(owner.client.get(download).status_code, 200)
        staged = self.root / "record-restore"
        staged.mkdir(mode=0o700)
        old_database = staged / "state.sqlite3"
        self.snapshot(old_database)
        old_database.chmod(0o600)
        key = str(uuid4())
        body = {"reason": "单条删除原因", "expectedRevision": 1}
        accepted = owner.client.request("DELETE", record_path, json=body, headers=owner.headers(key))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job = accepted.json()["data"]["deletionJobId"]
        with closing(sqlite3.connect(self.ledger)) as ledger:
            entry = ledger.execute("SELECT command_json FROM erasure_events WHERE event_id=?", (job,)).fetchone()[0]
            self.assertNotIn("单条删除原因", entry)
            self.assertNotIn("早期表达原文", entry)
        self.settings = replace(self.settings, database_path=old_database)
        with self.assertRaisesRegex(RecoveryError, "先重放删除清单"):
            self.client()
        self.assertEqual(replay(self.settings, clock=lambda: self.now), 1)
        with self.client() as restored:
            restored.cookies.update(owner.client.cookies)
            for path in (record_path, session_path):
                self.assertEqual(restored.get(path).status_code, 404)
            self.assertEqual(restored.get(download).status_code, 410)
            self.assertEqual(restored.get(f"/api/v1/expression-records/{retained}").status_code, 200)
            receipt = restored.get(f"/api/v1/jobs/{job}")
            self.assertEqual(receipt.status_code, 200, receipt.text)
            self.assertEqual(receipt.json()["data"]["resultRef"], record)
            repeated = restored.request("DELETE", record_path, json=body, headers=owner.headers(key))
            self.assertEqual(repeated.status_code, 202, repeated.text)
            self.assertEqual(repeated.json()["data"]["deletionJobId"], job)

        self.settings = replace(self.settings, database_path=earlier_db)
        self.assertEqual(replay(self.settings, clock=lambda: self.now), 1)
        with self.client() as restored:
            restored.cookies.update(owner.client.cookies)
            self.assertEqual(restored.get(session_path).status_code, 404)
            self.assertEqual(restored.get(operation(owner.child.child_id, draft_key)).status_code, 404)
            retry = self.post(replace(owner, client=restored), draft_body, draft_key)
            self.assertEqual(retry.status_code, 404, retry.text)
            receipt = restored.get(f"/api/v1/jobs/{job}")
            self.assertEqual(receipt.status_code, 200, receipt.text)
            self.assertEqual(receipt.json()["data"]["resultRef"], record)
            repeated = restored.request("DELETE", record_path, json=body, headers=owner.headers(key))
            self.assertEqual(repeated.status_code, 202, repeated.text)
            self.assertEqual(repeated.json()["data"]["deletionJobId"], job)
        with closing(sqlite3.connect(earlier_db)) as backup:
            versions = backup.execute(
                "SELECT count(*) FROM product_expression_session_versions WHERE session_id=?",
                (str(expression.session_id),),
            ).fetchone()
            self.assertEqual(versions, (0,))
