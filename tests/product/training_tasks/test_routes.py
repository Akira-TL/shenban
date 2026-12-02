from datetime import UTC, date, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from httpx import Response

from shenban.product.access import ProductAccess
from shenban.product.children.models import ConsentView
from shenban.product.database import connect
from shenban.product.errors import ProductError, handle_product_error, handle_product_validation
from shenban.product.plans.models import PlanVersion
from shenban.product.responses import ApiReply
from shenban.product.training_tasks import mount_training_tasks, schedule_plan
from tests.product.child_workspace.support import WorkspaceCase
from tests.product.training_tasks.support import insert_published, published_plan, task


class TaskRouteTests(WorkspaceCase):
    def setUp(self) -> None:
        super().setUp()
        self.now = datetime(2026, 12, 2, 15, 58, tzinfo=UTC)
        self.guardian = self.owner()
        app = FastAPI()
        app.add_exception_handler(ProductError, handle_product_error)
        app.add_exception_handler(RequestValidationError, handle_product_validation)
        router = APIRouter(prefix="/api/v1")
        mount_training_tasks(router, ProductAccess(self.settings, lambda: self.now))
        app.include_router(router)
        self.reader = self.enterContext(TestClient(app, base_url="https://testserver"))

    def _schedule(self, plan: PlanVersion, effective_on: date) -> UUID:
        delivery = uuid4()
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            insert_published(connection, plan, self.now)
            schedule_plan(connection, plan, effective_on, delivery, self.now)
        return delivery

    def _read(self, device: TestClient, query: str = "", *, child_id: str | None = None) -> Response:
        child = child_id or self.guardian.child.child_id
        cookie = self.settings.cookie_name
        token = device.cookies.get(cookie)
        headers = {"Cookie": f"{cookie}={token}"} if token is not None else None
        return cast(Response, self.reader.get(f"/api/v1/children/{child}/task-instances{query}", headers=headers))

    def test_family_midnight_gates_the_version_even_when_a_future_date_is_requested(self) -> None:
        today, tomorrow, following_day = date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)
        child_id, author_id = UUID(self.guardian.child.child_id), UUID(self.guardian.actor_id)
        old = published_plan(child_id, today, tomorrow, task("当前计划任务"), author_id=author_id)
        old_delivery = self._schedule(old, today)
        next_task = task("下一日生效任务")
        upcoming = published_plan(child_id, today, following_day, next_task, previous=old, author_id=author_id)
        next_delivery = self._schedule(upcoming, tomorrow)

        child_device, identity = self.other_device(self.guardian.actor_id)
        self.assertEqual(self.activate(child_device, str(child_id), identity.meta.csrf_token).status_code, 200)
        guardian_today = self._read(self.guardian.client)
        self.assertEqual(guardian_today.status_code, 200)
        self.assertEqual(guardian_today.headers["cache-control"], "no-store")
        self.assertEqual(guardian_today.json()["data"][0]["deliveryId"], str(old_delivery))
        self.assertEqual(self._read(child_device).json()["data"], guardian_today.json()["data"])
        for query in ("?date=2026-12-03", "?date=2026-12-03&status=scheduled", "?date=2026-12-04"):
            response = self._read(child_device, query)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["data"], [])
        withdrawn = self._read(child_device, "?date=2026-12-03&status=withdrawn").json()["data"]
        self.assertEqual([(row["deliveryId"], row["status"]) for row in withdrawn], [(str(old_delivery), "withdrawn")])

        self.now += timedelta(minutes=2)
        result = self._read(child_device)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["meta"]["requestId"], result.headers["x-request-id"])
        [instance] = result.json()["data"]
        self.assertEqual(
            instance,
            {
                "taskInstanceId": str(UUID(instance["taskInstanceId"])),
                "childId": str(child_id),
                "planVersionId": str(upcoming.plan_version_id),
                "planTaskId": str(next_task.plan_task_id),
                "deliveryId": str(next_delivery),
                "scheduledDate": "2026-12-03",
                "status": "scheduled",
                "completionEventId": None,
                "name": next_task.name,
                "contentVersionId": str(next_task.content_version_id),
                "minutesPerDay": next_task.minutes_per_day,
                "completionPolicyId": str(next_task.completion_policy_id),
                "revision": 1,
            },
        )
        self.assertEqual(self._read(self.guardian.client).json()["data"], [instance])
        [following] = self._read(child_device, "?date=2026-12-04").json()["data"]
        self.assertEqual((following["scheduledDate"], following["deliveryId"]), ("2026-12-04", str(next_delivery)))

    def test_task_queries_recheck_the_locked_child_and_primary_guardian_authority(self) -> None:
        child = self.guardian.child.child_id
        sibling = self.sibling(self.guardian)
        foreign_parent = self.owner()
        child_device, identity = self.other_device(self.guardian.actor_id)
        self.assertEqual(self.activate(child_device, child, identity.meta.csrf_token).status_code, 200)
        self.assertEqual(self._read(child_device, child_id=sibling.child_id).status_code, 403)
        self.assertEqual(self._read(self.guardian.client, child_id=sibling.child_id).status_code, 200)
        self.assertEqual(self._read(foreign_parent.client, "?status=completed").status_code, 404)
        with self.client() as anonymous:
            self.assertEqual(self._read(anonymous).status_code, 401)
        self.assertEqual(self._read(child_device).status_code, 200)

        current = self.guardian.client.get(f"/api/v1/children/{child}/consents")
        self.assertEqual(current.status_code, 200)
        consent = next(
            item
            for item in ApiReply[tuple[ConsentView, ...]].model_validate_json(current.content).data
            if item.purpose == "service"
        )
        revoked = self.guardian.client.post(
            f"/api/v1/consents/{consent.consent_id}/revoke",
            json={"reason": "撤回合成资料的必要服务同意", "expectedRevision": consent.revision},
            headers=self.guardian.headers(),
        )
        self.assertEqual(revoked.status_code, 200)
        for device in (child_device, self.guardian.client):
            result = self._read(device)
            self.assertEqual(result.status_code, 403)
            self.assertEqual(result.json()["error"]["code"], "GRANT_DENIED")

    def test_query_rejects_invalid_dates_statuses_and_repeated_fields(self) -> None:
        for query in (
            "?date=2026-02-29",
            "?date=2026-12-02T00:00:00",
            "?date=0",
            "?date=2026-12-02&date=2026-12-03",
            "?status=done",
            "?status=scheduled&status=completed",
        ):
            with self.subTest(query=query):
                result = self._read(self.guardian.client, query)
                self.assertEqual(result.status_code, 422)
                self.assertEqual(result.json()["error"]["code"], "VALIDATION_FAILED")
