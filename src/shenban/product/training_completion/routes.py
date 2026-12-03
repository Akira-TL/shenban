from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta
from shenban.product.rewards.service import Rewards
from shenban.product.training_completion.models import (
    CompleteTraining,
    CompletionReceipt,
    StaffTrainingHistory,
    TrainingFootprints,
)
from shenban.product.training_completion.schema import SCHEMA
from shenban.product.training_completion.service import TrainingCompletion


def mount_training_completion(router: APIRouter, access: ProductAccess, rewards: Rewards | None = None) -> None:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)
    service = TrainingCompletion(access, rewards)

    @router.post("/training-sessions/{training_session_id}/complete")
    def complete_training(
        training_session_id: UUID, body: CompleteTraining, request: Request, response: Response
    ) -> ApiReply[CompletionReceipt]:
        supplied = request.headers.getlist("Idempotency-Key")
        if supplied and supplied != [str(body.operation_id)]:
            raise ProductError(422, "VALIDATION_FAILED", "完成请求编号与操作编号不一致")
        result = service.complete(access.write(request), training_session_id, body)
        meta = response_meta(response, access.clock)
        meta.operation_id = str(body.operation_id)
        return ApiReply(data=result, meta=meta)

    @router.get("/training-sessions/{training_session_id}/completion")
    def read_completion(training_session_id: UUID, request: Request, response: Response) -> ApiReply[CompletionReceipt]:
        result = service.read(access.session(request), training_session_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock))

    @router.get("/children/{child_id}/training-completions")
    def training_footprints(child_id: UUID, request: Request, response: Response) -> ApiReply[TrainingFootprints]:
        result = service.footprints(access.session(request), child_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock))

    @router.get("/children/{child_id}/training-history")
    def staff_training_history(
        child_id: UUID,
        request: Request,
        response: Response,
        after: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        x_organization_id: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[StaffTrainingHistory]:
        org_id = organization_selection(request, x_organization_id)
        if org_id is None:
            raise ProductError(422, "VALIDATION_FAILED", "请选择读取训练流水的机构")
        if any(len(request.query_params.getlist(name)) > 1 for name in ("after", "limit")):
            raise ProductError(422, "VALIDATION_FAILED", "同一翻页参数只能提供一次")
        result, cursor = service.staff_history(access.session(request), child_id, org_id, after, limit)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = cursor, cursor is not None
        response.headers["Cache-Control"] = "no-store"
        return ApiReply(data=result, meta=meta)
