import sqlite3
from datetime import date

from shenban.product.training_tasks.models import TaskInstance, TaskStatus


def read_day_instances(
    conn: sqlite3.Connection, child_id: str, selected: date, today: date, status: TaskStatus | None = None
) -> tuple[TaskInstance, ...]:
    rows = conn.execute(
        "SELECT i.task_instance_id,i.child_id,i.plan_version_id,i.plan_task_id,i.delivery_id,i.scheduled_date,"
        "i.status,i.completion_event_id,i.name,i.content_version_id,i.minutes_per_day,"
        "i.completion_policy_id,i.revision "
        "FROM product_training_task_instances i JOIN product_plan_versions p "
        "ON p.plan_version_id=i.plan_version_id AND p.child_id=i.child_id "
        "WHERE i.child_id=? AND i.scheduled_date=? AND i.effective_on<=? AND p.version>0 AND p.status<>'draft' "
        "AND ((? IS NULL AND i.status NOT IN ('withdrawn','expired')) OR i.status=?) "
        "ORDER BY i.created_at,i.task_instance_id",
        (child_id, selected.isoformat(), today.isoformat(), status, status),
    )
    return tuple(
        TaskInstance(
            task_instance_id=row["task_instance_id"],
            child_id=row["child_id"],
            plan_version_id=row["plan_version_id"],
            plan_task_id=row["plan_task_id"],
            delivery_id=row["delivery_id"],
            scheduled_date=row["scheduled_date"],
            status=row["status"],
            completion_event_id=row["completion_event_id"],
            name=row["name"],
            content_version_id=row["content_version_id"],
            minutes_per_day=row["minutes_per_day"],
            completion_policy_id=row["completion_policy_id"],
            revision=row["revision"],
        )
        for row in rows
    )
