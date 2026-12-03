import json
from datetime import datetime
from sqlite3 import Connection
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.plan_batches.models import FrozenTarget, TargetSchedule
from shenban.product.plans.models import PlanVersion, PublishPreview
from shenban.product.plans.permissions import PlanAccess
from shenban.product.plans.publication import PolicyBoundPreview, Publications


def batch_draft(template: PlanVersion, child_id: UUID, item_id: UUID, access: PlanAccess) -> PlanVersion:
    tasks = tuple(
        task.model_copy(update={"plan_task_id": uuid5(item_id, str(task.plan_task_id))}) for task in template.tasks
    )
    derived_from = None
    if child_id == template.child_id:
        derived_from = template.plan_version_id if template.version > 0 else template.derived_from
    return PlanVersion(
        plan_id=uuid5(item_id, "plan"),
        plan_version_id=uuid5(item_id, "source"),
        child_id=child_id,
        version=0,
        revision=1,
        source="batch",
        author_id=UUID(access.permit.actor_id),
        derived_from=derived_from,
        goal=template.goal,
        start_date=template.start_date,
        end_date=template.end_date,
        timezone=access.timezone,
        tasks=tasks,
        status="draft",
        weekly_minutes=template.weekly_minutes,
    )


def current_conditions(conn: Connection, child_id: UUID, effective_at: datetime, timezone: str) -> tuple[int, str]:
    child = str(child_id)
    plans = conn.execute(
        "SELECT v.plan_version_id,v.version,v.status,v.revision,p.effective_on,p.superseded_on "
        "FROM product_plan_versions v LEFT JOIN product_plan_publications p USING(plan_version_id) "
        "WHERE v.child_id=? AND (v.status='draft' OR (v.version>0 AND v.version="
        "(SELECT MAX(version) FROM product_plan_versions WHERE child_id=?))) "
        "ORDER BY (v.status='draft') DESC,v.version DESC,v.plan_version_id",
        (child, child),
    ).fetchall()
    effective_day = effective_at.astimezone(ZoneInfo(timezone)).date()
    schedule = conn.execute(
        "SELECT task_instance_id,status,revision FROM product_training_task_instances "
        "WHERE child_id=? AND scheduled_date>=? AND status IN ('scheduled','in_progress','completed') "
        "ORDER BY task_instance_id",
        (child, effective_day.isoformat()),
    ).fetchall()
    value = (timezone, [tuple(row) for row in plans], [tuple(row) for row in schedule])
    return plans[0]["revision"] if plans else 0, secret_digest(json.dumps(value))


def calculate(
    publications: Publications,
    conn: Connection,
    session: ActiveSession,
    draft: PlanVersion,
    access: PlanAccess,
    instant: datetime,
    now: datetime,
) -> PolicyBoundPreview:
    return publications.calculate(
        conn, session, draft, access, instant.astimezone(ZoneInfo(access.timezone)).date(), now
    )


def schedule(preview: PublishPreview) -> TargetSchedule:
    return TargetSchedule(
        version=preview.next_version,
        timezone=preview.timezone,
        effective_at=preview.effective_at,
        coverage_start=preview.coverage_start,
        coverage_end=preview.coverage_end,
    )


def recheck(conn: Connection, frozen: FrozenTarget, access: PlanAccess, effective_at: datetime) -> None:
    revision, guard = current_conditions(conn, frozen.child_id, effective_at, access.timezone)
    if (frozen.expected_revision, frozen.guard) != (revision, guard):
        raise ProductError(409, "REVISION_CONFLICT", "目标儿童的计划版本或排程已变化", current_revision=revision)
