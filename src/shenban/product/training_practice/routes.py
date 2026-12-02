from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.responses import ApiReply, response_meta
from shenban.product.training_practice.models import StartSession, TrainingSession
from shenban.product.training_practice.schema import SCHEMA
from shenban.product.training_practice.sessions import TrainingSessions

OperationKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def mount_training_practice(router: APIRouter, access: ProductAccess) -> None:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)
    service = TrainingSessions(access)

    @router.post("/training-sessions", status_code=201)
    def start_training(
        body: StartSession, request: Request, response: Response, idempotency_key: OperationKey
    ) -> ApiReply[TrainingSession]:
        if len(request.headers.getlist("Idempotency-Key")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "只可提供一个训练操作编号")
        result = service.start(access.write(request), body, idempotency_key)
        meta = response_meta(response, access.clock, revision=result.revision)
        meta.operation_id = str(idempotency_key)
        return ApiReply(data=result, meta=meta)

    @router.get("/training-sessions/{training_session_id}")
    def training_session(training_session_id: UUID, request: Request, response: Response) -> ApiReply[TrainingSession]:
        result = service.read(access.session(request), training_session_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.revision))
