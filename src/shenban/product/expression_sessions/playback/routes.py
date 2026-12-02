from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.expression_sessions.playback.models import (
    PlaybackAttempt,
    PlaybackEvent,
    PlaybackInput,
    PlaybackReceipt,
    VoiceDirectory,
)
from shenban.product.expression_sessions.playback.service import PlaybackService
from shenban.product.expression_sessions.service import ExpressionSessions
from shenban.product.responses import ApiReply, response_meta


def mount_playback(router: APIRouter, access: ProductAccess, expressions: ExpressionSessions) -> None:
    service = PlaybackService(expressions)

    @router.get("/children/{child_id}/voices")
    def voices(child_id: UUID, request: Request, response: Response) -> ApiReply[VoiceDirectory]:
        session = access.session(request)
        return ApiReply(data=service.voices(session, child_id), meta=response_meta(response, access.clock))

    @router.post("/expression-sessions/{session_id}/playbacks", status_code=202)
    def create(
        session_id: UUID,
        body: PlaybackInput,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[PlaybackReceipt]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        value = service.create(session, session_id, body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id = 1, str(idempotency_key)
        return ApiReply(data=value, meta=meta)

    @router.get(
        "/playbacks/{playback_id}/audio",
        response_class=Response,
        responses={200: {"content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    def audio(playback_id: UUID, request: Request) -> Response:
        rendered = service.audio(access.session(request), playback_id)
        return Response(
            rendered.payload,
            media_type="audio/wav",
            headers={"Cache-Control": "private, no-store", "Cross-Origin-Resource-Policy": "same-origin"},
        )

    @router.post("/playbacks/{playback_id}/events")
    def event(
        playback_id: UUID,
        body: PlaybackEvent,
        request: Request,
        response: Response,
    ) -> ApiReply[PlaybackAttempt]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        value = service.event(session, playback_id, body, meta.request_id)
        meta.revision, meta.operation_id = value.revision, str(body.event_id)
        return ApiReply(data=value, meta=meta)
