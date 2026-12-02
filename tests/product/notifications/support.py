from datetime import date, timedelta
from time import monotonic, sleep
from unittest import TestCase
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.product.database import connect
from shenban.product.notifications import stage_plan_delivery
from shenban.product.plans.models import PlanVersion
from tests.product.plans.support import PlanRouteCase
from tests.product.support import ChildFixture

NOTIFICATIONS = "/api/v1/notifications"


def delivery_url(delivery_id: UUID) -> str:
    return f"/api/v1/plan-deliveries/{delivery_id}"


def wait_for_state(test: TestCase, client: TestClient, delivery_id: UUID, state: str) -> None:
    deadline = monotonic() + 5
    while True:
        reply = client.get(delivery_url(delivery_id))
        test.assertEqual(reply.status_code, 200, reply.text)
        if reply.json()["data"]["state"] == state:
            return
        test.assertLess(monotonic(), deadline, reply.text)
        sleep(0.05)


class NotificationCase(PlanRouteCase):
    def published_plan(self, owner: ChildFixture, *, effective_on: date, version: int = 1) -> tuple[UUID, PlanVersion]:
        plan = PlanVersion(
            plan_id=uuid4(),
            plan_version_id=uuid4(),
            child_id=UUID(owner.child.child_id),
            version=version,
            revision=1,
            source="guardian",
            author_id=UUID(owner.actor_id),
            derived_from=None,
            goal="每天练习表达",
            start_date=effective_on,
            end_date=effective_on + timedelta(days=7),
            timezone="Asia/Shanghai",
            tasks=(),
            status="published",
            weekly_minutes=0,
        )
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO product_plan_versions VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    str(plan.plan_version_id),
                    str(plan.plan_id),
                    str(plan.child_id),
                    plan.version,
                    plan.revision,
                    plan.status,
                    plan.model_dump_json(by_alias=True),
                    self.now.timestamp(),
                    self.now.timestamp(),
                ),
            )
            delivery_id = stage_plan_delivery(connection, plan, effective_on, self.now)
        return delivery_id, plan
