import sqlite3
import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from shenban.product.plans.models import PlanVersion
from shenban.product.plans.schema import SCHEMA as PLAN_SCHEMA
from shenban.product.training_tasks import schedule_plan
from shenban.product.training_tasks.schema import SCHEMA
from tests.product.training_tasks.support import insert_published, published_plan, task


class ScheduleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("CREATE TABLE product_children (child_id TEXT PRIMARY KEY)")
        self.connection.executescript(PLAN_SCHEMA + SCHEMA)
        self.child_id = uuid4()
        with self.connection:
            self.connection.execute("INSERT INTO product_children VALUES (?)", (str(self.child_id),))

    def test_calendar_clips_at_effective_day_and_schedules_both_inclusive_endpoints(self) -> None:
        weekdays = task("周一和周日练习", 65)
        leap_day = task("周二练习", 2)
        effective = date(2028, 2, 28)
        now = datetime(2028, 2, 27, 17, tzinfo=UTC)
        plan = published_plan(self.child_id, date(2028, 2, 26), date(2028, 3, 5), weekdays, leap_day)
        delivery = uuid4()
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            insert_published(self.connection, plan, now)
            self.assertEqual(schedule_plan(self.connection, plan, effective, delivery, now), 3)
            self.assertEqual(schedule_plan(self.connection, plan, effective, delivery, now), 0)
        rows = self.connection.execute(
            "SELECT scheduled_date, plan_task_id, delivery_id, status, revision, completion_event_id "
            "FROM product_training_task_instances ORDER BY scheduled_date"
        ).fetchall()
        self.assertEqual(
            rows,
            [
                ("2028-02-28", str(weekdays.plan_task_id), str(delivery), "scheduled", 1, None),
                ("2028-02-29", str(leap_day.plan_task_id), str(delivery), "scheduled", 1, None),
                ("2028-03-05", str(weekdays.plan_task_id), str(delivery), "scheduled", 1, None),
            ],
        )

    def test_publish_preserves_existing_training_and_withdraws_only_prior_scheduled_instances(self) -> None:
        first_day, effective, last_day = date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)
        initial = datetime(2026, 12, 2, 2, tzinfo=UTC)
        now = datetime(2026, 12, 3, 2, tzinfo=UTC)
        started, completed, pending = task("已开始任务"), task("已完成任务"), task("待练习任务")
        previous = published_plan(self.child_id, first_day, last_day, started, completed, pending)
        other_child = uuid4()
        other = published_plan(other_child, effective, effective, pending)
        previous_delivery = uuid4()
        event_id = str(uuid4())
        previous_id = str(previous.plan_version_id)
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            self.connection.execute("INSERT INTO product_children VALUES (?)", (str(other_child),))
            for plan, delivery in ((previous, previous_delivery), (other, uuid4())):
                insert_published(self.connection, plan, initial)
                schedule_plan(self.connection, plan, plan.start_date, delivery, initial)
            self.connection.executemany(
                "UPDATE product_training_task_instances SET status=?, completion_event_id=?, revision=? "
                "WHERE plan_version_id=? AND plan_task_id=? AND scheduled_date=?",
                (
                    ("in_progress", None, 2, previous_id, str(started.plan_task_id), "2026-12-03"),
                    ("completed", event_id, 3, previous_id, str(completed.plan_task_id), "2026-12-03"),
                ),
            )
        renamed = task("更名并换资源").model_copy(update={"plan_task_id": started.plan_task_id})
        equivalent = completed.model_copy(update={"plan_task_id": uuid4()})
        different_content = task(completed.name)
        different_goal = completed.model_copy(update={"plan_task_id": uuid4(), "name": "同一资源的另一个目标"})
        replacement = published_plan(
            self.child_id,
            first_day,
            last_day,
            renamed,
            equivalent,
            different_content,
            different_goal,
            previous=previous,
        )
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            insert_published(self.connection, replacement, now)
            self.assertEqual(schedule_plan(self.connection, replacement, effective, uuid4(), now), 6)
            self.assertEqual(schedule_plan(self.connection, previous, first_day, previous_delivery, initial), 0)

        def stored_on(plan: PlanVersion, day: str) -> set[tuple[str, str, str | None, int]]:
            rows = self.connection.execute(
                "SELECT plan_task_id,status,completion_event_id,revision FROM product_training_task_instances "
                "WHERE plan_version_id=? AND scheduled_date=?",
                (str(plan.plan_version_id), day),
            ).fetchall()
            return {(task_id, status, event, revision) for task_id, status, event, revision in rows}

        self.assertEqual(
            stored_on(previous, "2026-12-02"),
            {(str(item.plan_task_id), "scheduled", None, 1) for item in previous.tasks},
        )
        self.assertEqual(
            stored_on(previous, "2026-12-03"),
            {
                (str(started.plan_task_id), "in_progress", None, 2),
                (str(completed.plan_task_id), "completed", event_id, 3),
                (str(pending.plan_task_id), "withdrawn", None, 2),
            },
        )
        self.assertEqual(
            stored_on(previous, "2026-12-04"),
            {(str(item.plan_task_id), "withdrawn", None, 2) for item in previous.tasks},
        )
        self.assertEqual(stored_on(other, "2026-12-03"), {(str(pending.plan_task_id), "scheduled", None, 1)})
        self.assertEqual(
            stored_on(replacement, "2026-12-03"),
            {(str(item.plan_task_id), "scheduled", None, 1) for item in (different_content, different_goal)},
        )
        self.assertEqual(
            stored_on(replacement, "2026-12-04"),
            {(str(item.plan_task_id), "scheduled", None, 1) for item in replacement.tasks},
        )

    def test_plan_start_after_effective_day_and_last_supported_date_are_inclusive(self) -> None:
        effective = date(9999, 12, 30)
        start = date(9999, 12, 31)
        now = datetime(9999, 12, 29, 17, tzinfo=UTC)
        plan = published_plan(self.child_id, start, start, task("周四和周五的练习", 24))
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            insert_published(self.connection, plan, now)
            self.assertEqual(schedule_plan(self.connection, plan, effective, uuid4(), now), 1)
        rows = self.connection.execute("SELECT scheduled_date FROM product_training_task_instances").fetchall()
        self.assertEqual(rows, [("9999-12-31",)])

    def test_plan_and_tasks_share_rollback_and_explicit_plan_deletion_cascades(self) -> None:
        day = date(2026, 12, 3)
        now = datetime(2026, 12, 3, 2, tzinfo=UTC)
        previous = published_plan(self.child_id, day, day, task("已发布的练习"))
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            insert_published(self.connection, previous, now)
            self.assertEqual(schedule_plan(self.connection, previous, day, uuid4(), now), 1)

        replacement = published_plan(self.child_id, day, day, task("新发布的练习"), previous=previous)
        with self.assertRaisesRegex(RuntimeError, "后续发布写入失败"), self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            insert_published(self.connection, replacement, now)
            self.assertEqual(schedule_plan(self.connection, replacement, day, uuid4(), now), 1)
            raise RuntimeError("后续发布写入失败")
        rows = self.connection.execute(
            "SELECT plan_version_id,status,revision FROM product_training_task_instances"
        ).fetchall()
        self.assertEqual(rows, [(str(previous.plan_version_id), "scheduled", 1)])
        self.assertIsNone(
            self.connection.execute(
                "SELECT 1 FROM product_plan_versions WHERE plan_version_id=?", (str(replacement.plan_version_id),)
            ).fetchone()
        )
        with self.connection:
            self.connection.execute(
                "DELETE FROM product_plan_versions WHERE plan_version_id=?", (str(previous.plan_version_id),)
            )
        self.assertIsNone(self.connection.execute("SELECT 1 FROM product_training_task_instances").fetchone())

    def test_schedule_rejects_a_call_outside_the_publication_transaction(self) -> None:
        day = date(2026, 12, 3)
        now = datetime(2026, 12, 3, 2, tzinfo=UTC)
        plan = published_plan(self.child_id, day, day, task("只能在发布事务内排程"))
        with self.connection:
            insert_published(self.connection, plan, now)
        with self.assertRaisesRegex(ValueError, "发布事务"):
            schedule_plan(self.connection, plan, day, uuid4(), now)
        self.assertIsNone(self.connection.execute("SELECT 1 FROM product_training_task_instances").fetchone())
