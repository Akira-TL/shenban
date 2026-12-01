from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.children.models import ConsentPurpose
from shenban.product.errors import ErrorInfo, ErrorResponse, ProductError
from shenban.product.organizations.access import organization_selection
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.recordings.models import RecordingView
from shenban.product.recordings.ranges import InvalidRange
from shenban.product.recordings.streaming import PreparedMedia, RecordingStreamResponse
from shenban.product.responses import ApiReply, response_meta


def mount_recording_media(router: APIRouter, access: ProductAccess) -> None:
    service = RecordingMediaAccess(access)

    @router.get("/recordings/{recording_id}")
    def recording(
        recording_id: UUID,
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[RecordingView]:
        session = access.session(request)
        selected = organization_selection(request, x_organization_id)
        value = service.metadata(session, str(recording_id), selected)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @router.get("/recordings/{recording_id}/media")
    def media(
        recording_id: UUID,
        request: Request,
        response: Response,
        purpose: Annotated[ConsentPurpose, Query()],
        x_organization_id: Annotated[UUID | None, Header()] = None,
        range_header: Annotated[str | None, Header(alias="Range")] = None,
    ) -> Response:
        if len(request.query_params.getlist("purpose")) != 1 or len(request.headers.getlist("range")) > 1:
            raise ProductError(422, "VALIDATION_FAILED", "请提供唯一用途及至多一个范围标头")
        session = access.session(request)
        selected = organization_selection(request, x_organization_id)
        authorization = service.authorize(session, str(recording_id), purpose, selected)
        try:
            prepared = PreparedMedia(service, session, authorization, range_header)
        except InvalidRange as error:
            meta = response_meta(response, access.clock)
            content = ErrorResponse(error=ErrorInfo(code=error.code, message=error.message, request_id=meta.request_id))
            return Response(
                content.model_dump_json(by_alias=True),
                status_code=416,
                media_type="application/json",
                headers={
                    "Cache-Control": "no-store",
                    "Content-Range": f"bytes */{error.size}",
                    "X-Request-ID": meta.request_id,
                },
            )
        return RecordingStreamResponse(prepared)
