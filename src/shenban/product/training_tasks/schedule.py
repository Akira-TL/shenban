from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from shenban.product.plans.models import PlanTask, PlanVersion


def _scheduled_tasks(plan: PlanVersion, first_day: date) -> Iterator[tuple[str, PlanTask]]:
    for ordinal in range(first_day.toordinal(), plan.end_date.toordinal() + 1):
        day = date.fromordinal(ordinal)
        weekday = 1 << day.weekday()
        for task in plan.tasks:
            if task.weekday_mask & weekday:
                yield day.isoformat(), task


def unstarted_plan_tasks(
    conn: sqlite3.Connection, plan: PlanVersion, effective_on: date
) -> Iterator[tuple[str, PlanTask]]:
    first_day = max(plan.start_date, effective_on)
    started = conn.execute(
        "SELECT scheduled_date,plan_task_id,name,content_version_id FROM product_training_task_instances "
        "WHERE child_id=? AND scheduled_date BETWEEN ? AND ? AND status IN ('in_progress','completed')",
        (str(plan.child_id), first_day.isoformat(), plan.end_date.isoformat()),
    ).fetchall()
    started_tasks = {(day, task_id) for day, task_id, _, _ in started}
    started_targets = {(day, name, content_id) for day, _, name, content_id in started} if plan.derived_from else set()
    for day, task in _scheduled_tasks(plan, first_day):
        if (day, str(task.plan_task_id)) in started_tasks:
            continue
        if (day, task.name, str(task.content_version_id)) in started_targets:
            continue
        yield day, task


def schedule_plan(
    conn: sqlite3.Connection, plan: PlanVersion, effective_on: date, delivery_id: UUID, now: datetime
) -> int:
    if not conn.in_transaction:
        raise ValueError("训练任务必须写入计划发布事务")
    child_id = str(plan.child_id)
    version_id = str(plan.plan_version_id)
    delivery = str(delivery_id)
    effective = effective_on.isoformat()
    author_id = str(plan.author_id)
    timestamp = now.timestamp()
    conn.execute(
        "UPDATE product_training_task_instances SET status='withdrawn', revision=revision+1, updated_at=? "
        "WHERE child_id=? AND scheduled_date>=? AND status='scheduled' "
        "AND plan_version_id IN (SELECT plan_version_id FROM product_plan_versions WHERE child_id=? AND version<?)",
        (timestamp, child_id, effective, child_id, plan.version),
    )
    inserted = conn.executemany(
        "INSERT INTO product_training_task_instances "
        "(task_instance_id,child_id,plan_version_id,plan_task_id,delivery_id,scheduled_date,effective_on,"
        "name,content_version_id,minutes_per_day,completion_policy_id,created_by,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (plan_version_id,plan_task_id,scheduled_date) DO NOTHING",
        (
            (
                str(uuid4()),
                child_id,
                version_id,
                str(task.plan_task_id),
                delivery,
                day,
                effective,
                task.name,
                str(task.content_version_id),
                task.minutes_per_day,
                str(task.completion_policy_id),
                author_id,
                timestamp,
                timestamp,
            )
            for day, task in unstarted_plan_tasks(conn, plan, effective_on)
        ),
    )
    return inserted.rowcount
