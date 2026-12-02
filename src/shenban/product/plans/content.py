import sqlite3
from uuid import UUID, uuid4

from shenban.product.contents.catalog import CatalogEntry, ContentCatalog
from shenban.product.errors import FieldError, ProductError
from shenban.product.grants.models import DataOrigin
from shenban.product.identity.models import ActiveSession
from shenban.product.plans.models import PlanTask, TaskInput


def resolve_tasks(
    catalog: ContentCatalog,
    conn: sqlite3.Connection,
    session: ActiveSession,
    origin: DataOrigin,
    tasks: tuple[TaskInput, ...],
    previous: tuple[PlanTask, ...],
    *,
    ages: tuple[int, int] | None = None,
) -> tuple[PlanTask, ...]:
    known = {task.plan_task_id for task in previous}
    policies: dict[UUID, UUID] = {}
    saved: list[PlanTask] = []
    for index, task in enumerate(tasks):
        if task.plan_task_id is not None and task.plan_task_id not in known:
            raise invalid_task(index, "planTaskId", "任务标识不属于所编辑或引用的计划版本")
        version = task.content_version_id
        if version not in policies:
            row = catalog.published(conn, session, version)
            entry = CatalogEntry.model_validate_json(row["entry"])
            summary = entry.summary
            if summary.data_origin != origin or summary.version_id != version:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有该儿童可引用的已发布内容版本")
            if ages is not None and not (
                summary.age_range.min_years <= ages[0] <= ages[1] <= summary.age_range.max_years
            ):
                raise invalid_task(index, "contentVersionId", "儿童在本计划区间内的年龄与该内容适用范围不符")
            policy = summary.completion_policy
            if policy is None:
                raise invalid_task(index, "contentVersionId", "该内容版本没有获准的任务完成规则")
            if not catalog.current_summary(entry).available:
                raise ProductError(503, "SERVICE_UNAVAILABLE", "内容版本的媒体暂不可用，请重试", retryable=True)
            policies[version] = policy.completion_policy_id
        completion_policy = policies[version]
        if task.completion_policy_id not in (None, completion_policy):
            raise invalid_task(index, "completionPolicyId", "任务完成规则与指定的内容版本不一致")
        saved.append(
            PlanTask(
                plan_task_id=task.plan_task_id or uuid4(),
                name=task.name,
                content_version_id=version,
                weekday_mask=task.weekday_mask,
                days=task.days,
                minutes_per_day=task.minutes_per_day,
                completion_policy_id=completion_policy,
            )
        )
    return tuple(saved)


def invalid_task(index: int, field: str, message: str) -> ProductError:
    error = FieldError(field=f"tasks.{index}.{field}", code="INVALID_FIELD", message=message)
    return ProductError(422, "VALIDATION_FAILED", message, (error,))
