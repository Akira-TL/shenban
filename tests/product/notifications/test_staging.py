from datetime import date
from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.notifications import stage_plan_delivery
from shenban.product.plans.models import PlanVersion
from tests.product.support import ProductTestCase


class PlanDeliveryStagingTests(ProductTestCase):
    def test_stage_is_stable_and_rolls_back_with_the_publication(self) -> None:
        owner = self.registered_child()
        plan = PlanVersion(
            plan_id=uuid4(),
            plan_version_id=uuid4(),
            child_id=UUID(owner.child.child_id),
            version=1,
            revision=1,
            source="guardian",
            author_id=UUID(owner.actor_id),
            derived_from=None,
            goal="每天练习表达",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 12),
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
            delivery_id = stage_plan_delivery(connection, plan, plan.start_date, self.now)
            self.assertEqual(stage_plan_delivery(connection, plan, plan.start_date, self.now), delivery_id)
            staged = connection.execute(
                "SELECT o.event_type,o.resource_id,o.child_id,o.resource_version,o.delivered_at,d.state,d.attempts "
                "FROM product_plan_deliveries d JOIN product_outbox o USING(event_id) WHERE d.delivery_id=?",
                (str(delivery_id),),
            ).fetchall()
            self.assertEqual(
                staged, [("plan.published", str(plan.plan_version_id), str(plan.child_id), 1, None, "pending", 0)]
            )
            connection.rollback()

        with connect(self.settings) as connection:
            outbox = connection.execute(
                "SELECT 1 FROM product_outbox WHERE resource_id=?", (str(plan.plan_version_id),)
            )
            receipts = connection.execute(
                "SELECT 1 FROM product_plan_deliveries WHERE delivery_id=?", (str(delivery_id),)
            )
            self.assertIsNone(outbox.fetchone())
            self.assertIsNone(receipts.fetchone())
