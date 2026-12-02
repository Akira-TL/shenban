from dataclasses import replace
from datetime import date
from uuid import UUID

from shenban.product.database import ProductSettings, connect
from shenban.product.identity import issue_credential
from shenban.product.recovery.ledger import RecoveryError
from shenban.product.recovery.replay import replay
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.notifications.support import NOTIFICATIONS, NotificationCase, delivery_url, wait_for_state
from tests.product.support import ChildFixture, ProductTestCase


class DeliveryRecoveryTests(NotificationCase):
    def setUp(self) -> None:
        super().setUp()
        self.settings = replace(self.settings, erasure_ledger_path=self.root / "ledger.sqlite3")

    def request_deletion(self, owner: ChildFixture) -> UUID:
        scope = {"childId": owner.child.child_id, "resourceTypes": ["child_profile"]}
        credential = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now).credential
        proof = owner.client.post(
            f"{REQUESTS}/verification", json={**scope, "credential": credential}, headers=owner.headers()
        )
        self.assertEqual(proof.status_code, 201, proof.text)
        accepted = owner.client.post(
            REQUESTS,
            json={
                **scope,
                "reason": "验证整档删除后的计划投递",
                "guardianProofRef": proof.json()["data"]["guardianProofRef"],
            },
            headers=owner.headers(),
        )
        self.assertEqual(accepted.status_code, 202, accepted.text)
        return UUID(accepted.json()["data"]["job"]["jobId"])

    def assert_event_erased(self, settings: ProductSettings, event: str) -> None:
        with connect(settings) as conn:
            for table in ("product_outbox", "product_plan_deliveries", "product_notifications"):
                matches = conn.execute(f"SELECT 1 FROM {table} WHERE event_id=?", (event,)).fetchall()
                self.assertEqual(matches, [], table)

    def test_whole_child_erasure_and_old_backup_replay_remove_only_the_target_delivery(self) -> None:
        owner, other = self.registered_child(), self.registered_child()
        erased, _ = self.published_plan(owner, effective_on=date(2026, 12, 2))
        kept, _ = self.published_plan(other, effective_on=date(2026, 12, 2))
        wait_for_state(self, owner.client, erased, "delivered")
        wait_for_state(self, other.client, kept, "delivered")
        event = owner.client.get(delivery_url(erased)).json()["data"]["eventId"]
        retained_notices = other.client.get(NOTIFICATIONS).json()["data"]
        self.assertEqual(len(retained_notices), 1)

        backup = self.root / "old"
        backup.mkdir(mode=0o700)
        snapshot = replace(self.settings, database_path=backup / "state.sqlite3")
        with connect(self.settings) as source, connect(snapshot) as destination:
            source.backup(destination)
        job = self.request_deletion(owner)
        self.assertEqual(wait_for_deletion(self, owner, job).status, "succeeded")
        self.assert_event_erased(self.settings, event)
        self.assertEqual(owner.client.get(NOTIFICATIONS).json()["data"], [])
        self.assertEqual(other.client.get(NOTIFICATIONS).json()["data"], retained_notices)

        self.settings = snapshot
        with self.assertRaises(RecoveryError):
            ProductTestCase.client(self)
        self.assertEqual(replay(snapshot, clock=lambda: self.now), 1)
        self.assert_event_erased(snapshot, event)
        with ProductTestCase.client(self) as recovered:
            recovered.cookies.update(other.client.cookies)
            self.assertEqual(recovered.get(delivery_url(kept)).status_code, 200)
            self.assertEqual(recovered.get(NOTIFICATIONS).json()["data"], retained_notices)
