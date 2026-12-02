import os
from datetime import date, timedelta
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from shenban.product.child_workspace.routes import ChildWorkspaceReply
from shenban.product.contents.models import AgeRange
from shenban.product.database import connect
from shenban.product.identity import issue_credential
from shenban.product.identity.models import IdentityResponse
from shenban.product.notifications.models import DeliveryReceipt, NotificationPage
from shenban.product.plans.models import PlanVersion, PublicationReceipt, PublishPlan, PublishPreview
from shenban.product.responses import ApiReply
from shenban.product.training_tasks.models import TaskInstance
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.plans.support import CreateBody, PlanCase


class PublishedPlanTests(PlanCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict(os.environ, {"SHENBAN_SYNTHETIC_PLAN_PUBLISH": "1"}))
        super().setUp()

    def day(self) -> date:
        return self.now.astimezone(ZoneInfo("Asia/Shanghai")).date()

    def create_plan(self, body: CreateBody) -> PlanVersion:
        response = self.owner.client.post(self.child_plans, json=body, headers=self.owner.headers())
        self.assertEqual(response.status_code, 201, response.text)
        return ApiReply[PlanVersion].model_validate_json(response.content).data

    def draft(self) -> PlanVersion:
        book = self.training_book(22).model_copy(update={"age_range": AgeRange(min_years=5, max_years=12)})
        self.publish(book)
        task = self.task(book, minutes=6)
        task["weekdayMask"], task["days"] = 127, 7
        body = self.plan_body(task)
        today = self.day()
        body["startDate"] = today.isoformat()
        body["endDate"] = (today + timedelta(days=8)).isoformat()
        return self.create_plan(body)

    def preview(self, draft: PlanVersion, effective: date | None = None) -> PublishPreview:
        route = f"/api/v1/plans/{draft.plan_id}/publish-preview"
        query = {"effectiveDate": effective.isoformat()} if effective is not None else None
        response = self.owner.client.get(route, params=query)
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[PublishPreview].model_validate_json(response.content).data

    def confirm(self, preview: PublishPreview, key: str | None = None) -> PublicationReceipt:
        body = PublishPlan(
            expected_revision=preview.revision, effective_at=preview.effective_at, preview_hash=preview.preview_hash
        )
        response = self.owner.client.post(
            f"/api/v1/plans/{preview.plan_id}/publish",
            json=body.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(key),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return ApiReply[PublicationReceipt].model_validate_json(response.content).data

    def owner_tasks(self, day: date) -> tuple[TaskInstance, ...]:
        response = self.owner.client.get(
            f"/api/v1/children/{self.owner.child.child_id}/task-instances", params={"date": day.isoformat()}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[tuple[TaskInstance, ...]].model_validate_json(response.content).data

    def test_published_version_is_new_idempotent_and_only_effective_tasks_are_returned(self) -> None:
        draft = self.draft()
        view = self.preview(draft)
        self.assertEqual(
            (str(view.child_id), view.next_version, view.weekly_minutes), (self.owner.child.child_id, 1, 42)
        )
        key = str(uuid4())
        result = self.confirm(view, key)
        self.assertEqual((result.version, result.scheduled_count), (1, 8))
        self.assertNotEqual(result.plan_version_id, draft.plan_version_id)
        self.assertEqual(self.confirm(view, key), result)
        with connect(self.settings) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT resource_id,resource_version FROM product_outbox "
                    "WHERE child_id=? AND event_type='plan.published'",
                    (self.owner.child.child_id,),
                ).fetchall(),
                [(str(result.plan_version_id), 1)],
            )
        self.assertEqual(self.owner_tasks(view.coverage_start), ())
        self.now += timedelta(days=1)
        credential = issue_credential(self.settings, self.owner.actor_id, clock=lambda: self.now).credential
        ready = self.owner.client.post("/api/v1/session/login", json={"credential": credential})
        self.assertEqual(ready.status_code, 200, ready.text)
        entries = self.owner_tasks(view.coverage_start)
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0].plan_version_id, entries[0].minutes_per_day), (result.plan_version_id, 6))

    def test_new_publication_preserves_started_instance_and_keeps_old_snapshot(self) -> None:
        draft = self.draft()
        original = self.confirm(self.preview(draft, self.day()))
        (started,) = self.owner_tasks(self.day())
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_training_task_instances SET status='in_progress',revision=revision+1 "
                "WHERE task_instance_id=?",
                (str(started.task_instance_id),),
            )
        task = draft.tasks[0]
        derived = self.create_plan(
            {
                "goal": "调整后续安排",
                "startDate": draft.start_date.isoformat(),
                "endDate": draft.end_date.isoformat(),
                "timezone": draft.timezone,
                "derivedFrom": str(original.plan_version_id),
                "tasks": [
                    {
                        "name": task.name,
                        "planTaskId": str(task.plan_task_id),
                        "contentVersionId": str(task.content_version_id),
                        "weekdayMask": 127,
                        "days": 7,
                        "minutesPerDay": 8,
                    }
                ],
            }
        )
        revised = self.confirm(self.preview(derived, self.day()))
        self.assertEqual(revised.version, 2)
        (preserved,) = self.owner_tasks(self.day())
        self.assertEqual(
            (preserved.task_instance_id, preserved.status, preserved.minutes_per_day),
            (started.task_instance_id, "in_progress", 6),
        )
        (tomorrow,) = self.owner_tasks(self.day() + timedelta(days=1))
        self.assertEqual((tomorrow.plan_version_id, tomorrow.minutes_per_day), (revised.plan_version_id, 8))
        data = self.owner.client.get(self.child_plans)
        self.assertEqual(data.status_code, 200, data.text)
        original_version, latest = sorted(
            (PlanVersion.model_validate(row) for row in data.json()["data"]), key=lambda plan: plan.version
        )
        self.assertEqual(
            (original_version.status, original_version.goal, original_version.tasks[0].minutes_per_day),
            ("superseded", draft.goal, 6),
        )
        self.assertEqual(
            (latest.status, latest.derived_from, latest.delivery_id),
            ("active", original.plan_version_id, revised.delivery_id),
        )

    def test_gate_and_changed_preview_create_no_publication(self) -> None:
        draft = self.draft()
        route = f"/api/v1/plans/{draft.plan_id}"
        with patch.dict(os.environ, {"SHENBAN_SYNTHETIC_PLAN_PUBLISH": "0"}):
            unavailable = self.owner.client.get(route + "/publish-preview")
            self.assertEqual(unavailable.status_code, 503, unavailable.text)
        preview = self.preview(draft, self.day())
        command = PublishPlan(
            expected_revision=draft.revision, effective_at=preview.effective_at, preview_hash="0" * 64
        )
        refused = self.owner.client.post(
            route + "/publish", json=command.model_dump(mode="json", by_alias=True), headers=self.owner.headers()
        )
        self.assertEqual(refused.status_code, 409, refused.text)
        with connect(self.settings) as connection:
            connection.execute(
                "CREATE TRIGGER stop_plan_commit BEFORE INSERT ON product_plan_publish_operations "
                "BEGIN SELECT RAISE(ABORT,'simulated storage failure'); END"
            )
        headers = self.owner.headers()
        body = command.model_copy(update={"preview_hash": preview.preview_hash}).model_dump(mode="json", by_alias=True)
        failed = self.owner.client.post(route + "/publish", json=body, headers=headers)
        self.assertEqual(failed.status_code, 503, failed.text)
        self.assertEqual(self.owner_tasks(self.day()), ())
        with connect(self.settings) as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM product_outbox WHERE event_type='plan.published'").fetchone(),
                (0,),
            )
            connection.execute("DROP TRIGGER stop_plan_commit")
        self.assertEqual(self.confirm(preview, headers["Idempotency-Key"]).version, 1)

    def test_preview_rejects_a_derived_plan_with_only_an_already_started_slot(self) -> None:
        draft = self.draft()
        release = self.confirm(self.preview(draft, self.day()))
        (started,) = self.owner_tasks(self.day())
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_training_task_instances SET status='in_progress',revision=revision+1 "
                "WHERE task_instance_id=?",
                (str(started.task_instance_id),),
            )
        task = draft.tasks[0]
        today = self.day().isoformat()
        derived = self.create_plan(
            {
                "goal": "调整今天的同项训练",
                "startDate": today,
                "endDate": today,
                "timezone": draft.timezone,
                "derivedFrom": str(release.plan_version_id),
                "tasks": [
                    {
                        "name": task.name,
                        "planTaskId": str(task.plan_task_id),
                        "contentVersionId": str(task.content_version_id),
                        "weekdayMask": 127,
                        "days": 7,
                        "minutesPerDay": 8,
                    }
                ],
            }
        )
        response = self.owner.client.get(
            f"/api/v1/plans/{derived.plan_id}/publish-preview", params={"effectiveDate": today}
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["error"]["fieldErrors"][0]["field"], "effectiveAt")
        (remaining,) = self.owner_tasks(self.day())
        self.assertEqual((remaining.task_instance_id, remaining.status), (started.task_instance_id, "in_progress"))

    def test_delivery_and_authenticated_child_acknowledgment_are_separate_from_reading(self) -> None:
        release = self.confirm(self.preview(self.draft(), self.day()))
        path = f"/api/v1/plan-deliveries/{release.delivery_id}"
        deadline = monotonic() + 8
        while True:
            fetched = self.owner.client.get(path)
            self.assertEqual(fetched.status_code, 200, fetched.text)
            delivery = ApiReply[DeliveryReceipt].model_validate_json(fetched.content).data
            if delivery.state == "delivered":
                break
            if monotonic() >= deadline:
                self.fail(f"待投递事件未实际入站：{delivery.state}")
            sleep(0.08)
        self.assertIsNone(delivery.acknowledged_at)
        inbox = self.owner.client.get("/api/v1/notifications")
        self.assertEqual(inbox.status_code, 200, inbox.text)
        (notice,) = NotificationPage.model_validate_json(inbox.content).data
        self.assertEqual(
            (notice.resource_id, notice.resource_version, notice.read_at),
            (release.plan_version_id, release.version, None),
        )
        denied = self.owner.client.post(path + "/acknowledge", headers=self.owner.headers())
        self.assertEqual(denied.status_code, 403, denied.text)
        with self.client() as child:
            signed = issue_credential(self.settings, self.owner.actor_id, clock=lambda: self.now).credential
            login = child.post("/api/v1/session/login", json={"credential": signed})
            self.assertEqual(login.status_code, 200, login.text)
            guardian = IdentityResponse.model_validate_json(login.content)
            entered = child.post(
                "/api/v1/session/child",
                json={"childId": self.owner.child.child_id, "confirmed": True},
                headers={"X-CSRF-Token": guardian.meta.csrf_token},
            )
            self.assertEqual(entered.status_code, 200, entered.text)
            child_workspace = ChildWorkspaceReply.model_validate_json(entered.content)
            ready = child.get(f"/api/v1/children/{self.owner.child.child_id}/task-instances")
            self.assertEqual(ready.status_code, 200, ready.text)
            (shown,) = ApiReply[tuple[TaskInstance, ...]].model_validate_json(ready.content).data
            self.assertEqual(shown.delivery_id, release.delivery_id)
            acknowledgment = child.post(
                path + "/acknowledge", headers={"X-CSRF-Token": child_workspace.meta.csrf_token}
            )
            self.assertEqual(acknowledgment.status_code, 200, acknowledgment.text)
        after = self.owner.client.get(path)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(ApiReply[DeliveryReceipt].model_validate_json(after.content).data.state, "acknowledged")
        reread = self.owner.client.get("/api/v1/notifications")
        (not_read,) = NotificationPage.model_validate_json(reread.content).data
        self.assertIsNone(not_read.read_at)

    def test_child_erasure_removes_published_plan_tasks_and_delivery(self) -> None:
        release = self.confirm(self.preview(self.draft(), self.day()))
        self.assertEqual(len(self.owner_tasks(self.day())), 1)
        request = {"childId": self.owner.child.child_id, "resourceTypes": ["child_profile"]}
        token = issue_credential(self.settings, self.owner.actor_id, clock=lambda: self.now).credential
        proof = self.owner.client.post(
            f"{REQUESTS}/verification",
            json={**request, "credential": token},
            headers=self.owner.headers(),
        )
        self.assertEqual(proof.status_code, 201, proof.text)
        queued = self.owner.client.post(
            REQUESTS,
            json={
                **request,
                "reason": "合成计划处置演练",
                "guardianProofRef": proof.json()["data"]["guardianProofRef"],
            },
            headers=self.owner.headers(),
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        terminal = wait_for_deletion(self, self.owner, UUID(queued.json()["data"]["job"]["jobId"]))
        self.assertEqual(terminal.status, "succeeded")
        with connect(self.settings) as connection:
            for table in ("product_plan_versions", "product_training_task_instances", "product_plan_deliveries"):
                self.assertEqual(
                    connection.execute(
                        f"SELECT count(*) FROM {table} WHERE child_id=?", (self.owner.child.child_id,)
                    ).fetchone(),
                    (0,),
                )
            gone = connection.execute(
                "SELECT 1 FROM product_outbox WHERE resource_id=?", (str(release.plan_version_id),)
            )
            self.assertIsNone(gone.fetchone())
            self.assertFalse(connection.execute("PRAGMA foreign_key_check").fetchall())
