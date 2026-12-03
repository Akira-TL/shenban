from uuid import UUID

from fastapi import APIRouter, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.responses import ApiReply, response_meta
from shenban.product.training_completion.models import CompleteTraining, CompletionReceipt, TrainingFootprints
from shenban.product.training_completion.schema import SCHEMA
from shenban.product.training_completion.service import TrainingCompletion


def mount_training_completion(router: APIRouter, access: ProductAccess) -> None:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)
    service = TrainingCompletion(access)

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
