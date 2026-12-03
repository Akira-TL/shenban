from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.errors import ProductError
from shenban.product.pronunciation.models import Feedback
from shenban.product.pronunciation.service import Pronunciation
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.responses import ApiReply, response_meta

PATH = "/training-sessions/{training_session_id}/attempts/{attempt_id}/pronunciation"
DEMO_PATH = PATH + "/{evaluation_id}/syllables/{target_id}/{asset_id}"


def mount_pronunciation(
    router: APIRouter,
    access: ProductAccess,
    catalog: ContentCatalog | None = None,
    media: RecordingMediaAccess | None = None,
) -> Pronunciation:
    service = Pronunciation(
        access,
        catalog if catalog is not None else ContentCatalog(access.settings, access.clock),
        media if media is not None else RecordingMediaAccess(access),
    )

    @router.get(PATH)
    def read(
        training_session_id: UUID,
        attempt_id: UUID,
        request: Request,
        response: Response,
    ) -> ApiReply[Feedback]:
        session = access.session(request)
        data = service.read(session, training_session_id, attempt_id)
        return ApiReply(data=data, meta=response_meta(response, access.clock))

    @router.get(DEMO_PATH, response_class=Response)
    @router.head(DEMO_PATH, response_class=Response)
    def syllable_demo(
        training_session_id: UUID,
        attempt_id: UUID,
        evaluation_id: UUID,
        target_id: UUID,
        asset_id: UUID,
        request: Request,
    ) -> Response:
        access.origin(request)
        session = access.session(request)
        payload = service.syllable_audio(session, training_session_id, attempt_id, evaluation_id, target_id, asset_id)
        response = Response(
            None if request.method == "HEAD" else payload,
            media_type="audio/wav",
            headers={
                "Content-Length": str(len(payload)),
                "Cross-Origin-Resource-Policy": "same-origin",
                "X-Content-Type-Options": "nosniff",
            },
        )
        response_meta(response, access.clock)
        return response

    @router.post(PATH)
    def evaluate(
        training_session_id: UUID,
        attempt_id: UUID,
        request: Request,
        response: Response,
        operation: Annotated[UUID, Header(alias="Idempotency-Key")],
    ) -> ApiReply[Feedback]:
        session = access.write(request)
        if len(request.headers.getlist("idempotency-key")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的评估操作标识")
        meta = response_meta(response, access.clock)
        data = service.read(session, training_session_id, attempt_id, operation)
        meta.operation_id = str(operation)
        return ApiReply(data=data, meta=meta)

    return service
