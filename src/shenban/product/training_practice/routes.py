from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.responses import ApiReply, response_meta
from shenban.product.training_practice.attempts import TrainingAttempts
from shenban.product.training_practice.limit_routes import mount_training_limits
from shenban.product.training_practice.models import (
    ScenarioSession,
    StartSession,
    SubmitAttempt,
    TrainingAttempt,
    TrainingSession,
)
from shenban.product.training_practice.schema import SCHEMA
from shenban.product.training_practice.sessions import TrainingSessions

OperationKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def mount_training_practice(router: APIRouter, access: ProductAccess) -> None:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)
    mount_training_limits(router, access)
    service = TrainingSessions(access)
    attempts = TrainingAttempts(access, service.catalog)

    @router.get("/children/{child_id}/scenario-sessions")
    def scenario_sessions(
        child_id: UUID,
        request: Request,
        response: Response,
        after: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ApiReply[tuple[ScenarioSession, ...]]:
        data, cursor = service.scenarios(access.session(request), child_id, after, limit)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = cursor, cursor is not None
        response.headers["Cache-Control"] = "no-store"
        return ApiReply(data=data, meta=meta)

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

    @router.post("/training-sessions/{training_session_id}/attempts", status_code=202)
    def submit_training_attempt(
        training_session_id: UUID, body: SubmitAttempt, request: Request, response: Response
    ) -> ApiReply[TrainingAttempt]:
        supplied = request.headers.getlist("Idempotency-Key")
        if supplied and supplied != [str(body.attempt_id)]:
            raise ProductError(422, "VALIDATION_FAILED", "训练尝试编号与操作编号不一致")
        result = attempts.submit(access.write(request), training_session_id, body)
        meta = response_meta(response, access.clock)
        meta.operation_id = str(body.attempt_id)
        return ApiReply(data=result, meta=meta)

    @router.get("/training-sessions/{training_session_id}/attempts")
    def training_attempts(
        training_session_id: UUID, request: Request, response: Response
    ) -> ApiReply[tuple[TrainingAttempt, ...]]:
        data = attempts.read(access.session(request), training_session_id)
        return ApiReply(data=data, meta=response_meta(response, access.clock))
