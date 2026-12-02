from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.expression_sessions.confirmation import (
    ConfirmationInput,
    ConfirmationReceipt,
    ExpressionConfirmation,
)
from shenban.product.expression_sessions.models import (
    CreateExpression,
    ExpressionOperation,
    ExpressionSession,
    SceneChoices,
)
from shenban.product.expression_sessions.service import ExpressionSessions
from shenban.product.responses import ApiReply, response_meta


def mount_expression_sessions(router: APIRouter, access: ProductAccess, service: ExpressionSessions) -> None:
    confirmation = ExpressionConfirmation(service)

    @router.get("/children/{child_id}/scenes/{scene_id}/phrases")
    def phrases(child_id: UUID, scene_id: UUID, request: Request, response: Response) -> ApiReply[SceneChoices]:
        choices = service.choices(access.session(request), child_id, scene_id)
        return ApiReply(data=choices, meta=response_meta(response, access.clock, revision=choices.scene_revision))

    @router.post("/children/{child_id}/expression-sessions", status_code=201)
    def create_expression(
        child_id: UUID,
        body: CreateExpression,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[ExpressionSession]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        result = service.create(session, child_id, body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = result.revision, str(idempotency_key), access.clock()
        return ApiReply(data=result, meta=meta)

    @router.get("/children/{child_id}/expression-sessions/{session_id}")
    def current_expression(
        child_id: UUID, session_id: UUID, request: Request, response: Response
    ) -> ApiReply[ExpressionSession]:
        result = service.current(access.session(request), child_id, session_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.revision))

    @router.get("/children/{child_id}/expression-session-operations/{operation_id}")
    def expression_operation(
        child_id: UUID, operation_id: UUID, request: Request, response: Response
    ) -> ApiReply[ExpressionOperation]:
        result = service.operation(access.session(request), child_id, operation_id)
        meta = response_meta(response, access.clock, revision=result.result.revision)
        meta.operation_id = str(operation_id)
        return ApiReply(data=result, meta=meta)

    @router.post("/expression-sessions/{session_id}/confirm")
    def confirm(
        session_id: UUID,
        body: ConfirmationInput,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[ConfirmationReceipt]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        result = confirmation.confirm(session, session_id, body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = (
            result.confirmed_revision,
            str(idempotency_key),
            access.clock(),
        )
        return ApiReply(data=result, meta=meta)
