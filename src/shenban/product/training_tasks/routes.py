import sqlite3
from datetime import date
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import require_child_activity
from shenban.product.database import connect
from shenban.product.errors import FieldError, ProductError
from shenban.product.responses import ApiReply, response_meta
from shenban.product.training_tasks.models import TaskInstance, TaskStatus
from shenban.product.training_tasks.schema import SCHEMA
from shenban.product.training_tasks.store import read_day_instances


def mount_training_tasks(router: APIRouter, access: ProductAccess) -> None:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)

    @router.get("/children/{child_id}/task-instances")
    def task_instances(
        child_id: UUID,
        request: Request,
        response: Response,
        selected: Annotated[date | None, Query(alias="date")] = None,
        status: TaskStatus | None = None,
    ) -> ApiReply[tuple[TaskInstance, ...]]:
        session = access.session(request)
        for field in ("date", "status"):
            if len(request.query_params.getlist(field)) > 1:
                message = "同一查询字段只能提供一次"
                error = FieldError(field=field, code="INVALID_FIELD", message=message)
                raise ProductError(422, "VALIDATION_FAILED", message, (error,))
        if selected is not None and request.query_params["date"] != selected.isoformat():
            message = "日期须使用 YYYY-MM-DD 格式"
            error = FieldError(field="date", code="INVALID_FIELD", message=message)
            raise ProductError(422, "VALIDATION_FAILED", message, (error,))
        now = access.clock()
        try:
            with connect(access.settings) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN")
                activity = require_child_activity(conn, access.settings, access.identities, session, str(child_id), now)
                today = now.astimezone(ZoneInfo(activity.timezone)).date()
                data = read_day_instances(conn, activity.child_id, selected or today, today, status)
        except (sqlite3.Error, OSError, ValueError, ZoneInfoNotFoundError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "训练任务暂时无法核对，请稍后重试", retryable=True) from None
        return ApiReply(data=data, meta=response_meta(response, lambda: now))
