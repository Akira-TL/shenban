import os
from datetime import date, timedelta
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.children.models import ConsentView
from shenban.product.consents.models import RevokeConsent, RevokedConsent
from shenban.product.contents.models import AgeRange
from shenban.product.notifications.models import MarkRead, MarkReadResult, Notification, NotificationPage
from shenban.product.plan_withdrawals.models import WithdrawalAccepted, WithdrawalResult, WithdrawPlan
from shenban.product.plans.models import PlanListReply, PlanVersion, PublicationReceipt, PublishPlan, PublishPreview
from shenban.product.responses import ApiReply
from tests.product.notifications.support import NOTIFICATIONS, wait_for_state
from tests.product.plans.support import PlanCase, TaskBody
from tests.product.support import ChildFixture


class NotificationHistoryTests(PlanCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict(os.environ, {"SHENBAN_SYNTHETIC_PLAN_PUBLISH": "1"}))
        super().setUp()

    def publish_plan(self, owner: ChildFixture, task: TaskBody, effective_on: date, goal: str) -> PublicationReceipt:
        body = self.plan_body(task)
        body["goal"] = goal
        body["startDate"] = effective_on.isoformat()
        body["endDate"] = (effective_on + timedelta(days=2)).isoformat()
        client = owner.client
        draft_reply = client.post(f"/api/v1/children/{owner.child.child_id}/plans", json=body, headers=owner.headers())
        self.assertEqual(draft_reply.status_code, 201, draft_reply.text)
        draft = ApiReply[PlanVersion].model_validate_json(draft_reply.content).data
        path = f"/api/v1/plans/{draft.plan_id}"
        preview_reply = client.get(path + "/publish-preview", params={"effectiveDate": effective_on.isoformat()})
        self.assertEqual(preview_reply.status_code, 200, preview_reply.text)
        preview = ApiReply[PublishPreview].model_validate_json(preview_reply.content).data
        publish = PublishPlan(
            expected_revision=draft.revision, effective_at=preview.effective_at, preview_hash=preview.preview_hash
        )
        reply = client.post(
            path + "/publish", json=publish.model_dump(mode="json", by_alias=True), headers=owner.headers()
        )
        self.assertEqual(reply.status_code, 201, reply.text)
        receipt = ApiReply[PublicationReceipt].model_validate_json(reply.content).data
        wait_for_state(self, client, receipt.delivery_id, "delivered")
        return receipt

    def inbox(self, owner: ChildFixture) -> tuple[Notification, ...]:
        reply = owner.client.get(NOTIFICATIONS)
        self.assertEqual(reply.status_code, 200, reply.text)
        return NotificationPage.model_validate_json(reply.content).data

    def open_plan(self, notice: Notification) -> PlanVersion:
        self.assertEqual(notice.event_type, "plan.published")
        self.assertEqual(notice.recipient_id, UUID(self.owner.actor_id))
        self.assertEqual(notice.child_id, UUID(self.owner.child.child_id))
        reply = self.owner.client.get(f"/api/v1/children/{notice.child_id}/plans")
        self.assertEqual(reply.status_code, 200, reply.text)
        versions = PlanListReply.model_validate_json(reply.content).data
        matches = [plan for plan in versions if plan.plan_version_id == notice.resource_id]
        self.assertEqual(len(matches), 1, reply.text)
        (version,) = matches
        self.assertEqual((version.child_id, version.version), (notice.child_id, notice.resource_version))
        return version

    def assert_mark_read(self, owner: ChildFixture, notice: Notification, updated_count: int) -> None:
        command = MarkRead(read=True, ids=(notice.notification_id,))
        reply = owner.client.patch(
            NOTIFICATIONS,
            json=command.model_dump(mode="json", by_alias=True, exclude_none=True),
            headers=owner.headers(),
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(ApiReply[MarkReadResult].model_validate_json(reply.content).data.updated_count, updated_count)

    def withdraw(self, plan: PlanVersion) -> None:
        client = self.owner.client
        command = WithdrawPlan(effective_at=self.now, reason="调整本周练习", expected_revision=plan.revision)
        accepted = client.post(
            f"/api/v1/plan-versions/{plan.plan_version_id}/withdraw",
            json=command.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(accepted.status_code, 202, accepted.text)
        withdrawal_id = ApiReply[WithdrawalAccepted].model_validate_json(accepted.content).data.withdrawal_id
        deadline = monotonic() + 5
        while True:
            reply = client.get(f"/api/v1/plan-withdrawals/{withdrawal_id}")
            self.assertEqual(reply.status_code, 200, reply.text)
            receipt = ApiReply[WithdrawalResult].model_validate_json(reply.content).data
            if receipt.status != "queued":
                self.assertEqual(receipt.status, "succeeded", reply.text)
                self.assertEqual(
                    (receipt.withdrawal_id, receipt.child_id, receipt.plan_version_id),
                    (withdrawal_id, plan.child_id, plan.plan_version_id),
                )
                return
            self.assertLess(monotonic(), deadline, reply.text)
            sleep(0.05)

    def service_consent(self) -> ConsentView:
        reply = self.owner.client.get(
            f"/api/v1/children/{self.owner.child.child_id}/consents", params={"includeHistory": True}
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        (consent,) = [
            item
            for item in ApiReply[tuple[ConsentView, ...]].model_validate_json(reply.content).data
            if item.purpose == "service"
        ]
        return consent

    def revoke_service(self) -> None:
        consent = self.service_consent()
        self.assertIsNone(consent.revoked_at)
        command = RevokeConsent(reason="撤销必要服务同意", expected_revision=consent.revision)
        reply = self.owner.client.post(
            f"/api/v1/consents/{consent.consent_id}/revoke",
            json=command.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        receipt = ApiReply[RevokedConsent].model_validate_json(reply.content).data
        stored = self.service_consent()
        self.assertEqual(
            (stored.consent_id, stored.revision, stored.revoked_at),
            (consent.consent_id, consent.revision + 1, self.now),
        )
        self.assertEqual(
            (receipt.consent_id, receipt.revision, receipt.revoked_at),
            (stored.consent_id, stored.revision, stored.revoked_at),
        )

    def test_historical_plan_notifications_open_exact_versions_and_recheck_service_consent(self) -> None:
        today = self.now.astimezone(ZoneInfo("Asia/Shanghai")).date()
        book = self.training_book(71).model_copy(update={"age_range": AgeRange(min_years=5, max_years=12)})
        self.publish(book)
        task = self.task(book)
        task["weekdayMask"], task["days"] = 127, 7

        first = self.publish_plan(self.owner, task, today, "练习早晨问候")
        (original,) = self.inbox(self.owner)
        self.now += timedelta(seconds=1)
        second = self.publish_plan(self.owner, task, today + timedelta(days=1), "练习晚间问候")
        newest, history = self.inbox(self.owner)
        self.assertEqual(history, original)
        self.assertEqual((first.version, second.version), (1, 2))
        self.assertEqual(
            [(notice.resource_id, notice.resource_version) for notice in (newest, history)],
            [(second.plan_version_id, second.version), (first.plan_version_id, first.version)],
        )
        old_plan = self.open_plan(history)
        self.assertEqual((old_plan.goal, self.open_plan(newest).goal), ("练习早晨问候", "练习晚间问候"))
        self.assertIsNone(history.read_at)
        self.assertIsNone(newest.read_at)

        other = self.registered_child()
        separate = self.publish_plan(other, task, today, "另一个家庭的问候练习")
        (other_notice,) = self.inbox(other)
        self.assertEqual(other_notice.resource_id, separate.plan_version_id)
        self.assert_mark_read(other, history, 0)
        self.assertEqual(self.inbox(other), (other_notice,))
        self.assertEqual(self.inbox(self.owner), (newest, history))

        self.now += timedelta(seconds=1)
        self.assert_mark_read(self.owner, newest, 1)
        marked, unread_history = self.inbox(self.owner)
        self.assertEqual(marked.notification_id, newest.notification_id)
        self.assertEqual(marked.read_at, self.now)
        self.assertEqual(unread_history, history)

        self.withdraw(old_plan)
        deadline = monotonic() + 5
        notices = self.inbox(self.owner)
        while not any(notice.event_type == "plan.withdrawn" for notice in notices):
            self.assertLess(monotonic(), deadline, "已生效的撤回尚未送达家长收件箱")
            sleep(0.05)
            notices = self.inbox(self.owner)
        withdrawal, current, older = notices
        self.assertEqual((current, older), (marked, history))
        self.assertEqual(withdrawal.event_type, "plan.withdrawn")
        self.assertEqual(withdrawal.recipient_id, history.recipient_id)
        self.assertEqual(
            (withdrawal.child_id, withdrawal.resource_id, withdrawal.resource_version),
            (history.child_id, history.resource_id, history.resource_version),
        )
        target_path = f"{NOTIFICATIONS}/{withdrawal.notification_id}/target"
        target_query = {"eventId": str(withdrawal.event_id)}
        target = self.owner.client.get(target_path, params=target_query)
        self.assertEqual(target.status_code, 200, target.text)
        self.assertEqual(ApiReply[Notification].model_validate_json(target.content).data, withdrawal)

        withdrawn = self.open_plan(history)
        self.assertEqual(withdrawn.status, "withdrawn")
        self.assertEqual((withdrawn.goal, withdrawn.tasks), (old_plan.goal, old_plan.tasks))
        edit = self.owner.client.put(
            f"/api/v1/plans/{withdrawn.plan_id}/draft",
            json=self.replacement(withdrawn.revision),
            headers=self.owner.headers(),
        )
        self.assertEqual(edit.status_code, 409, edit.text)
        self.assertEqual(edit.json()["error"]["code"], "STATE_TRANSITION_INVALID")
        self.assertEqual(self.open_plan(history), withdrawn)

        self.revoke_service()
        denied = self.owner.client.get(f"/api/v1/children/{history.child_id}/plans")
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["error"]["code"], "GRANT_DENIED")
        self.assertNotIn("data", denied.json())
        self.assertEqual(self.owner.client.get(target_path, params=target_query).status_code, 404)
        self.assertEqual(self.inbox(self.owner), ())
        self.assert_mark_read(self.owner, history, 0)
        self.assertEqual(self.inbox(other), (other_notice,))
