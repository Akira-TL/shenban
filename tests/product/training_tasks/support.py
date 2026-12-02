import sqlite3
from datetime import date, datetime
from uuid import UUID, uuid4

from shenban.product.plans.models import PlanTask, PlanVersion


def task(name: str, mask: int = 127) -> PlanTask:
    return PlanTask(
        plan_task_id=uuid4(),
        name=name,
        content_version_id=uuid4(),
        weekday_mask=mask,
        days=mask.bit_count(),
        minutes_per_day=5,
        completion_policy_id=uuid4(),
    )


def published_plan(
    child_id: UUID,
    start: date,
    end: date,
    *tasks: PlanTask,
    previous: PlanVersion | None = None,
    author_id: UUID | None = None,
) -> PlanVersion:
    return PlanVersion(
        plan_id=previous.plan_id if previous is not None else uuid4(),
        plan_version_id=uuid4(),
        child_id=child_id,
        version=previous.version + 1 if previous is not None else 1,
        revision=1,
        source="guardian",
        author_id=author_id or uuid4(),
        derived_from=previous.plan_version_id if previous is not None else None,
        goal="合成排程验证",
        start_date=start,
        end_date=end,
        timezone="Asia/Shanghai",
        tasks=tasks,
        status="published",
        weekly_minutes=sum(item.days * item.minutes_per_day for item in tasks),
    )


def insert_published(connection: sqlite3.Connection, plan: PlanVersion, now: datetime) -> None:
    connection.execute(
        "INSERT INTO product_plan_versions "
        "(plan_version_id,plan_id,child_id,version,revision,status,snapshot_json,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            str(plan.plan_version_id),
            str(plan.plan_id),
            str(plan.child_id),
            plan.version,
            plan.revision,
            plan.status,
            plan.model_dump_json(by_alias=True),
            now.timestamp(),
            now.timestamp(),
        ),
    )
