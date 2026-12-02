from datetime import date, timedelta

from shenban.product.database import connect
from tests.product.notifications.support import NOTIFICATIONS, NotificationCase, delivery_url, wait_for_state


class PlanDeliveryTests(NotificationCase):
    def test_worker_publishes_the_exact_receipt_and_the_primary_guardian_notification(self) -> None:
        owner = self.registered_child()
        delivery, plan = self.published_plan(owner, effective_on=date(2026, 12, 2))
        wait_for_state(self, owner.client, delivery, "delivered")
        receipt = owner.client.get(delivery_url(delivery)).json()["data"]
        self.assertEqual(
            (receipt["deliveryId"], receipt["planVersionId"], receipt["attempts"]),
            (str(delivery), str(plan.plan_version_id), 1),
        )
        self.assertIsNotNone(receipt["deliveredAt"])
        self.assertIsNone(receipt["acknowledgedAt"])

        reply = owner.client.get(NOTIFICATIONS)
        self.assertEqual(reply.status_code, 200, reply.text)
        (notice,) = reply.json()["data"]
        self.assertEqual(
            notice,
            {
                "notificationId": notice["notificationId"],
                "recipientId": owner.actor_id,
                "eventId": receipt["eventId"],
                "eventType": "plan.published",
                "childId": str(plan.child_id),
                "resourceId": str(plan.plan_version_id),
                "resourceVersion": 1,
                "readAt": None,
                "createdAt": receipt["deliveredAt"],
            },
        )
        with self.client():
            self.assertEqual(owner.client.get(NOTIFICATIONS).json()["data"], [notice])

    def test_failed_commit_retries_the_same_event_with_one_recipient_write(self) -> None:
        owner = self.registered_child()
        with connect(self.settings) as conn:
            conn.execute(
                "CREATE TRIGGER block_plan_outbox BEFORE UPDATE OF delivered_at ON product_outbox "
                "WHEN OLD.event_type='plan.published' BEGIN SELECT RAISE(ABORT, 'unavailable'); END"
            )
        delivery, _ = self.published_plan(owner, effective_on=date(2026, 12, 2))
        wait_for_state(self, owner.client, delivery, "failed")
        failure = owner.client.get(delivery_url(delivery)).json()["data"]
        self.assertEqual((failure["attempts"], failure["deliveredAt"], failure["acknowledgedAt"]), (1, None, None))
        self.assertEqual(owner.client.get(NOTIFICATIONS).json()["data"], [])

        with connect(self.settings) as conn:
            conn.execute("DROP TRIGGER block_plan_outbox")
        self.now += timedelta(seconds=1)
        wait_for_state(self, owner.client, delivery, "delivered")
        success = owner.client.get(delivery_url(delivery)).json()["data"]
        self.assertEqual((success["eventId"], success["attempts"]), (failure["eventId"], 2))
        (notice,) = owner.client.get(NOTIFICATIONS).json()["data"]
        self.assertEqual(notice["eventId"], failure["eventId"])
