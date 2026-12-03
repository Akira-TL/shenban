import sqlite3
import unittest
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from shenban.product.overview.metrics import TrainingFacts, read_training_facts
from shenban.product.plans.models import PlanStatus
from shenban.product.plans.schema import SCHEMA as PLAN_SCHEMA
from shenban.product.training_completion.schema import SCHEMA as COMPLETION_SCHEMA
from shenban.product.training_practice.schema import SCHEMA as SESSION_SCHEMA
from shenban.product.training_tasks.models import TaskStatus
from shenban.product.training_tasks.schema import SCHEMA as TASK_SCHEMA

SHANGHAI = ZoneInfo("Asia/Shanghai")
DEC_3 = date(2026, 12, 3)
DEC_4 = date(2026, 12, 4)
DEC_5 = date(2026, 12, 5)


class TrainingFactsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(self.conn.close)
        self.conn.executescript(
            "PRAGMA foreign_keys=ON;"
            "CREATE TABLE product_children (child_id TEXT PRIMARY KEY);"
            "CREATE TABLE identity_users (user_id TEXT PRIMARY KEY);"
            "INSERT INTO product_children VALUES ('child'),('sibling');"
            "INSERT INTO identity_users VALUES ('actor');"
            + PLAN_SCHEMA
            + TASK_SCHEMA
            + SESSION_SCHEMA
            + COMPLETION_SCHEMA
        )

    def plan(self, plan: str, status: PlanStatus, *, child: str = "child", version: int = 1) -> None:
        self.conn.execute(
            "INSERT INTO product_plan_versions "
            "(plan_version_id,plan_id,child_id,version,revision,status,snapshot_json,created_at,updated_at) "
            "VALUES (?,?,?,?,1,?,'{}',0,0)",
            (plan, plan, child, version, status),
        )

    def task(
        self,
        task: str,
        day: date,
        status: TaskStatus = "scheduled",
        *,
        plan: str = "current",
        child: str = "child",
        event: str | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO product_training_task_instances "
            "(task_instance_id,child_id,plan_version_id,plan_task_id,delivery_id,scheduled_date,effective_on,"
            "status,completion_event_id,name,content_version_id,minutes_per_day,completion_policy_id,"
            "created_by,created_at,updated_at) "
            "VALUES (?,?,?,?,'delivery',?,?,?,?,?,'content',10,'policy','actor',0,0)",
            (task, child, plan, task, day.isoformat(), day.isoformat(), status, event, task),
        )

    def completion(self, event: str, task: str, *, child: str = "child") -> None:
        ended_at = datetime(2026, 12, 3, 16, 1, tzinfo=UTC).timestamp()
        self.conn.execute(
            "INSERT INTO product_training_sessions "
            "(training_session_id,child_id,task_instance_id,content_version_id,actor_id,started_at,ended_at,status) "
            "VALUES (?,?,?,'content','actor',?,?,'completed')",
            (event, child, task, ended_at - 60, ended_at),
        )
        self.conn.execute(
            "INSERT INTO product_training_completions "
            "(completion_event_id,training_session_id,task_instance_id,child_id,completed_on,ended_at,receipt_json) "
            "VALUES (?,?,?,?,'2026-12-04',?,'{}')",
            (event, event, task, child, ended_at),
        )

    def session(
        self,
        session: str,
        started_at: datetime,
        intervals: str | bytes,
        *,
        child: str = "child",
        stored_duration_ms: int = 0,
    ) -> None:
        self.conn.execute(
            "INSERT INTO product_training_sessions "
            "(training_session_id,child_id,content_version_id,actor_id,started_at,"
            "active_intervals,effective_duration_ms) "
            "VALUES (?,?,?,'actor',?,?,?)",
            (session, child, session, started_at.timestamp(), intervals, stored_duration_ms),
        )

    def facts(self, start: date, end: date, now: datetime, timezone: ZoneInfo = SHANGHAI) -> TrainingFacts:
        with self.conn:
            self.conn.execute("BEGIN")
            facts = read_training_facts(self.conn, "child", start, end, timezone, now)
            self.assertTrue(self.conn.in_transaction)
        return facts

    def test_counts_effective_tasks_and_verifies_completion_identity(self) -> None:
        self.plan("current", "published", version=2)
        self.plan("historical", "withdrawn")
        self.plan("draft", "draft", version=0)
        self.plan("superseded-draft", "superseded", version=0)
        self.plan("sibling-plan", "published", child="sibling")
        self.task("completed", DEC_3, "completed", plan="historical", event="confirmed")
        self.task("expired", DEC_3, "expired", plan="historical")
        self.task("today", DEC_4)
        self.task("future", DEC_5)
        self.task("too-early", date(2026, 12, 2))
        self.task("withdrawn", DEC_3, "withdrawn", plan="historical")
        self.task("draft-task", DEC_4, plan="draft")
        self.task("superseded-draft-task", DEC_4, plan="superseded-draft")
        self.task("sibling-task", DEC_4, plan="sibling-plan", child="sibling")
        self.task("wrong-plan", DEC_4, plan="sibling-plan")
        self.task("missing-receipt", DEC_3, "completed", event="missing")
        self.task("wrong-child", DEC_3, "completed", event="sibling-event")
        self.task("wrong-event", DEC_3, "completed", event="expected-event")
        self.task("wrong-task", DEC_3, "completed", event="confirmed")
        self.completion("confirmed", "completed")
        self.completion("sibling-event", "wrong-child", child="sibling")
        self.completion("other-event", "wrong-event")

        now = datetime(2026, 12, 3, 16, 2, tzinfo=UTC)
        self.assertEqual(self.facts(DEC_3, DEC_5, now), TrainingFacts(1, 7, None, 0))
        self.assertEqual(self.facts(DEC_3, DEC_3, now), TrainingFacts(1, 6, None, 0))
        self.assertEqual(self.facts(DEC_5, DEC_5, now), TrainingFacts(0, 0, None, 0))

    def test_clips_and_merges_activity_across_family_midnights(self) -> None:
        self.conn.row_factory = sqlite3.Row
        self.session(
            "crosses-start",
            datetime(2026, 12, 2, 15, 59, 58, tzinfo=UTC),
            b'[{"startMs":1000,"endMs":4000},{"startMs":8000,"endMs":9000}]',
        )
        self.session("overlap", datetime(2026, 12, 2, 16, 0, 1, tzinfo=UTC), '[{"startMs":0,"endMs":4000}]')
        self.session("contained", datetime(2026, 12, 2, 16, 0, 2, tzinfo=UTC), '[{"startMs":0,"endMs":1000}]')
        self.session("crosses-end", datetime(2026, 12, 3, 15, 59, 58, tzinfo=UTC), '[{"startMs":1000,"endMs":5000}]')
        self.session("ends-at-start", datetime(2026, 12, 2, 15, 59, 59, tzinfo=UTC), '[{"startMs":0,"endMs":1000}]')
        self.session("starts-at-end", datetime(2026, 12, 3, 16, tzinfo=UTC), '[{"startMs":0,"endMs":1000}]')
        self.session("sibling", datetime(2026, 12, 3, 12, tzinfo=UTC), '[{"startMs":0,"endMs":9000}]', child="sibling")

        self.assertEqual(self.facts(DEC_3, DEC_3, datetime(2026, 12, 4, tzinfo=UTC)), TrainingFacts(0, 0, 7000, 4))

    def test_assigns_family_schedule_and_elapsed_time_once_across_organization_days(self) -> None:
        self.plan("current", "published")
        self.task("prior", DEC_3, "completed", event="prior-completion")
        self.completion("prior-completion", "prior")
        self.task("current", DEC_4)
        self.session(
            "crosses-organization-day",
            datetime(2026, 12, 3, 15, 59, 59, tzinfo=UTC),
            '[{"startMs":0,"endMs":3000}]',
        )
        family_zone = ZoneInfo("America/Los_Angeles")
        now = datetime(2026, 12, 5, 0, tzinfo=UTC)
        first = read_training_facts(
            self.conn,
            "child",
            DEC_3,
            DEC_3,
            family_zone,
            now,
            reporting_timezone=SHANGHAI,
        )
        second = read_training_facts(
            self.conn,
            "child",
            DEC_4,
            DEC_4,
            family_zone,
            now,
            reporting_timezone=SHANGHAI,
        )
        self.assertEqual(first, TrainingFacts(1, 1, 1000, 1))
        self.assertEqual(second, TrainingFacts(0, 1, 2000, 1))

    def test_duration_is_unknown_when_no_session_has_measurable_activity(self) -> None:
        before = datetime(2026, 12, 3, 15, tzinfo=UTC)
        now = datetime(2026, 12, 3, 15, 1, tzinfo=UTC)
        self.session("empty", before, "[]", stored_duration_ms=60_000)
        self.session("missing", before, "null")
        self.session("later", before, '[{"startMs":60000,"endMs":90000}]')

        self.assertEqual(self.facts(DEC_3, DEC_3, now), TrainingFacts(0, 0, None, 0))

    def test_clips_todays_activity_at_the_current_instant(self) -> None:
        self.session(
            "active",
            datetime(2026, 12, 3, 15, 59, 59, 999500, tzinfo=UTC),
            '[{"startMs":0,"endMs":10000}]',
        )
        now = datetime(2026, 12, 3, 16, 0, 2, 750000, tzinfo=UTC)
        self.session("starts-at-now", now, '[{"startMs":0,"endMs":10000}]')
        sub_millisecond = datetime(2026, 12, 3, 16, 0, 0, 750, tzinfo=UTC)

        self.assertEqual(self.facts(DEC_4, DEC_5, now), TrainingFacts(0, 0, 2750, 1))
        self.assertEqual(self.facts(DEC_4, DEC_5, sub_millisecond), TrainingFacts(0, 0, 0, 1))

    def test_includes_activity_in_extra_hour_when_daylight_saving_ends(self) -> None:
        zone = ZoneInfo("America/New_York")
        day = date(2026, 11, 1)
        self.session("fall-back", datetime(2026, 11, 2, 4, 59, 58, tzinfo=UTC), '[{"startMs":1000,"endMs":4000}]')

        self.assertEqual(
            self.facts(day, day, datetime(2026, 11, 2, 12, tzinfo=UTC), zone), TrainingFacts(0, 0, 1000, 1)
        )
