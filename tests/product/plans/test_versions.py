from contextlib import closing
from datetime import date, timedelta
from sqlite3 import connect as connect_sqlite
from typing import Literal
from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.plans import erase_child_plans
from shenban.product.plans.models import PlanVersion
from tests.product.plans.support import PlanRouteCase
from tests.product.support import ChildFixture


class PlanVersionTests(PlanRouteCase):
    def seed_version(
        self,
        owner: ChildFixture,
        plan_id: UUID,
        version: int,
        status: Literal["published", "superseded"],
    ) -> PlanVersion:
        plan = PlanVersion(
            plan_id=plan_id,
            plan_version_id=uuid4(),
            child_id=UUID(owner.child.child_id),
            version=version,
            revision=1,
            source="therapist",
            author_id=uuid4(),
            derived_from=None,
            goal=f"既有版本{version}",
            start_date=date(2026, 11, 24),
            end_date=date(2026, 12, 16),
            timezone="Asia/Shanghai",
            tasks=(),
            status=status,
            weekly_minutes=0,
        )
        timestamp = (self.now - timedelta(days=3 - version)).timestamp()
        with connect(self.settings) as conn:
            conn.execute(
                "INSERT INTO product_plan_versions "
                "(plan_version_id,plan_id,child_id,version,revision,status,snapshot_json,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    str(plan.plan_version_id),
                    str(plan_id),
                    str(plan.child_id),
                    plan.version,
                    plan.revision,
                    plan.status,
                    plan.model_dump_json(by_alias=True),
                    timestamp,
                    timestamp,
                ),
            )
        return plan

    def test_pagination_and_derivation_use_exact_same_child_history_without_mutating_it(self) -> None:
        owner, other = self.registered_child(), self.registered_child()
        plan_id = uuid4()
        historical = self.seed_version(owner, plan_id, 1, "superseded")
        published = self.seed_version(owner, plan_id, 2, "published")
        foreign = self.seed_version(other, uuid4(), 1, "published")
        client = owner.client
        plans = f"/api/v1/children/{owner.child.child_id}/plans"
        foreign_plans = f"/api/v1/children/{other.child.child_id}/plans"
        first = client.get(plans, params={"limit": 1})
        self.assertEqual(first.status_code, 200, first.text)
        page = first.json()
        self.assertEqual(page["data"], [published.model_dump(mode="json", by_alias=True)])
        self.assertTrue(page["meta"]["hasMore"])
        cursor = page["meta"]["nextCursor"]
        second = client.get(plans, params={"cursor": cursor, "limit": 1}).json()
        self.assertEqual(second["data"], [historical.model_dump(mode="json", by_alias=True)])
        self.assertFalse(second["meta"]["hasMore"])
        self.assertEqual(client.get(plans, params={"cursor": cursor, "status": "draft"}).status_code, 422)
        self.assertEqual(other.client.get(foreign_plans, params={"cursor": cursor}).status_code, 422)
        self.assertEqual(client.get(plans, params={"status": "draft"}).json()["data"], [])

        direct = client.put(f"/api/v1/plans/{plan_id}/draft", json=self.replacement(1), headers=owner.headers())
        self.assertEqual((direct.status_code, direct.json()["error"]["code"]), (409, "STATE_TRANSITION_INVALID"))
        body = self.plan_body()
        for target in (foreign.plan_version_id, uuid4(), published.plan_id):
            body["derivedFrom"] = str(target)
            rejected = client.post(plans, json=body, headers=owner.headers())
            self.assertEqual(rejected.status_code, 404, rejected.text)
        body["derivedFrom"] = str(historical.plan_version_id)
        response = client.post(plans, json=body, headers=owner.headers())
        self.assertEqual(response.status_code, 201, response.text)
        draft = response.json()["data"]
        self.assertEqual((draft["derivedFrom"], draft["version"]), (str(historical.plan_version_id), 0))
        replaced = client.put(
            f"/api/v1/plans/{draft['planId']}/draft", json=self.replacement(1), headers=owner.headers()
        )
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.assertEqual(replaced.json()["data"]["derivedFrom"], draft["derivedFrom"])
        for earlier in (historical, published):
            listing = client.get(plans, params={"status": earlier.status})
            self.assertEqual(listing.json()["data"], [earlier.model_dump(mode="json", by_alias=True)])

    def test_erasure_is_child_scoped_and_runs_inside_the_callers_transaction(self) -> None:
        owner, other = self.registered_child(), self.registered_child()
        plan_ids: list[str] = []
        for child in (owner, other):
            plans = f"/api/v1/children/{child.child.child_id}/plans"
            created = child.client.post(plans, json=self.plan_body(), headers=child.headers())
            self.assertEqual(created.status_code, 201, created.text)
            draft = created.json()["data"]
            plan_ids.append(draft["planVersionId"])
            saved = child.client.put(
                f"/api/v1/plans/{draft['planId']}/draft", json=self.replacement(1), headers=child.headers()
            )
            self.assertEqual(saved.status_code, 200, saved.text)
        earlier = self.seed_version(owner, uuid4(), 2, "published")
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            erase_child_plans(conn, owner.child.child_id)
            conn.rollback()
            rows = owner.client.get(f"/api/v1/children/{owner.child.child_id}/plans").json()["data"]
            self.assertEqual({row["planVersionId"] for row in rows}, {plan_ids[0], str(earlier.plan_version_id)})
            conn.execute("BEGIN IMMEDIATE")
            erase_child_plans(conn, owner.child.child_id)
            erase_child_plans(conn, owner.child.child_id)
            for table, count in (
                ("product_plan_draft_operations", 2),
                ("product_plan_draft_history", 2),
                ("product_plan_versions", 1),
            ):
                found = conn.execute(f"SELECT plan_version_id FROM {table}").fetchall()
                self.assertEqual(found, [(plan_ids[1],)] * count)
        self.assertEqual(owner.client.get(f"/api/v1/children/{owner.child.child_id}/plans").json()["data"], [])
        with closing(connect_sqlite(":memory:")) as prior_schema:
            erase_child_plans(prior_schema, owner.child.child_id)
