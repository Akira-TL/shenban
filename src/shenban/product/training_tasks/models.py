from datetime import date
from typing import Literal
from uuid import UUID

from shenban.product.errors import ApiModel

TaskStatus = Literal["scheduled", "in_progress", "completed", "withdrawn", "expired"]


class TaskInstance(ApiModel):
    task_instance_id: UUID
    child_id: UUID
    plan_version_id: UUID
    plan_task_id: UUID
    delivery_id: UUID
    scheduled_date: date
    status: TaskStatus
    completion_event_id: UUID | None
    name: str
    content_version_id: UUID
    minutes_per_day: int
    completion_policy_id: UUID
    revision: int
