import os
from datetime import date, timedelta
from unittest.mock import patch
from uuid import UUID

from shenban.product.contents.models import AgeRange
from shenban.product.identity import issue_credential
from shenban.product.plans.models import PlanVersion, PublicationReceipt, PublishPlan, PublishPreview
from shenban.product.responses import ApiReply
from tests.product.notifications.support import NOTIFICATIONS, delivery_url, wait_for_state
from tests.product.plans.support import PlanCase


class AcknowledgementTests(PlanCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict(os.environ, {"SHENBAN_SYNTHETIC_PLAN_PUBLISH": "1"}))
        super().setUp()
        self.now += timedelta(hours=7, minutes=59)

    def publish_training(self) -> PublicationReceipt:
        book = self.training_book(24).model_copy(update={"age_range": AgeRange(min_years=5, max_years=12)})
        self.publish(book)
        task = self.task(book)
        task["weekdayMask"], task["days"] = 127, 7
        draft = self.owner.client.post(self.child_plans, json=self.plan_body(task), headers=self.owner.headers())
        self.assertEqual(draft.status_code, 201, draft.text)
        plan = ApiReply[PlanVersion].model_validate_json(draft.content).data
        route = f"/api/v1/plans/{plan.plan_id}"
        preview = self.owner.client.get(route + "/publish-preview")
        self.assertEqual(preview.status_code, 200, preview.text)
        view = ApiReply[PublishPreview].model_validate_json(preview.content).data
        self.assertEqual(view.effective_date, date(2026, 12, 2))
        body = PublishPlan(
            expected_revision=plan.revision, effective_at=view.effective_at, preview_hash=view.preview_hash
        )
        response = self.owner.client.post(
            route + "/publish", json=body.model_dump(mode="json", by_alias=True), headers=self.owner.headers()
        )
        self.assertEqual(response.status_code, 201, response.text)
        return ApiReply[PublicationReceipt].model_validate_json(response.content).data

    def test_only_current_child_mode_acknowledges_at_the_published_local_day(self) -> None:
        operation = self.publish_training()
        child_id = self.owner.child.child_id
        url = delivery_url(operation.delivery_id)
        endpoint = url + "/acknowledge"
        self.assertEqual(self.owner.client.post(endpoint, headers=self.owner.headers()).status_code, 403)

        child = self.client()
        issued = issue_credential(self.settings, self.owner.actor_id, clock=lambda: self.now)
        login = child.post("/api/v1/session/login", json={"credential": issued.credential})
        self.assertEqual(login.status_code, 200, login.text)
        activate = child.post(
            "/api/v1/session/child",
            json={"childId": child_id, "confirmed": True},
            headers={"X-CSRF-Token": login.json()["meta"]["csrfToken"]},
        )
        self.assertEqual(activate.status_code, 200, activate.text)
        headers = {"X-CSRF-Token": activate.json()["meta"]["csrfToken"]}
        early = child.post(endpoint, headers=headers)
        self.assertEqual(early.status_code, 409, early.text)

        self.now += timedelta(minutes=1)
        tasks = child.get(f"/api/v1/children/{child_id}/task-instances")
        self.assertEqual(tasks.status_code, 200, tasks.text)
        (task,) = tasks.json()["data"]
        self.assertEqual(UUID(task["deliveryId"]), operation.delivery_id)
        observer = self.client()
        issued = issue_credential(self.settings, self.owner.actor_id, clock=lambda: self.now)
        self.assertEqual(
            observer.post("/api/v1/session/login", json={"credential": issued.credential}).status_code, 200
        )
        self.assertIsNone(observer.get(url).json()["data"]["acknowledgedAt"])

        wait_for_state(self, observer, operation.delivery_id, "delivered")
        accepted = child.post(endpoint, headers=headers)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        receipt = accepted.json()["data"]
        self.assertEqual(receipt["state"], "acknowledged")
        self.assertEqual(receipt["acknowledgedAt"], "2026-12-01T16:00:00Z")
        self.now += timedelta(minutes=1)
        self.assertEqual(child.post(endpoint, headers=headers).json()["data"], receipt)
        self.assertIsNone(observer.get(NOTIFICATIONS).json()["data"][0]["readAt"])
