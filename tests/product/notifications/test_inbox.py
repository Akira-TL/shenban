from datetime import date

from tests.product.notifications.support import NOTIFICATIONS, NotificationCase, delivery_url, wait_for_state


class InboxTests(NotificationCase):
    def test_pagination_and_mark_all_keep_later_messages_unread_under_the_same_clock(self) -> None:
        owner = self.registered_child()
        for version in (1, 2):
            delivery, _ = self.published_plan(owner, effective_on=date(2026, 12, 2), version=version)
            wait_for_state(self, owner.client, delivery, "delivered")

        first = owner.client.get(NOTIFICATIONS, params={"limit": 1})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual([item["resourceVersion"] for item in first.json()["data"]], [2])
        meta = first.json()["meta"]
        self.assertTrue(meta["hasMore"])

        later, _ = self.published_plan(owner, effective_on=date(2026, 12, 2), version=3)
        wait_for_state(self, owner.client, later, "delivered")
        next_page = owner.client.get(NOTIFICATIONS, params={"cursor": meta["nextCursor"], "limit": 1})
        self.assertEqual(next_page.status_code, 200, next_page.text)
        self.assertEqual([item["resourceVersion"] for item in next_page.json()["data"]], [1])
        self.assertEqual(next_page.json()["meta"]["asOf"], meta["asOf"])

        mark = owner.client.patch(
            NOTIFICATIONS, json={"read": True, "allBefore": meta["asOf"]}, headers=owner.headers()
        )
        self.assertEqual(mark.status_code, 200, mark.text)
        self.assertEqual(mark.json()["data"], {"updatedCount": 2})
        unread = owner.client.get(NOTIFICATIONS, params={"unreadOnly": "true"})
        (queued,) = unread.json()["data"]
        self.assertEqual(queued["resourceVersion"], 3)
        changed = owner.client.patch(
            NOTIFICATIONS, json={"read": True, "ids": [queued["notificationId"]]}, headers=owner.headers()
        )
        self.assertEqual(changed.json()["data"], {"updatedCount": 1})
        self.assertEqual(owner.client.get(delivery_url(later)).json()["data"]["state"], "delivered")
