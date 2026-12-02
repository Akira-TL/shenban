import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from shenban.product.identity import issue_credential
from shenban.product.recovery.ledger import RecoveryError
from tests.product.deletion_requests.support import REQUESTS
from tests.product.expression_exports.support import ExportCase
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
