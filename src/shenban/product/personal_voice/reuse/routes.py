from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.collections.routes import operation_key
from shenban.product.errors import ProductError
from shenban.product.personal_voice.reuse.models import (
    ConfirmReuse,
    RemoveReuse,
    ReuseDirectory,
    ReuseOutcome,
    ReusedSamples,
)
from shenban.product.personal_voice.reuse.service import VoiceReuses
from shenban.product.responses import ApiReply, response_meta


def mount_voice_reuses(router: APIRouter, service: VoiceReuses) -> None:
    access = service.access

    @router.get("/children/{child_id}/voice-reuse")
    def directory(
        child_id: UUID,
        request: Request,
        response: Response,
        plan_version_id: Annotated[UUID | None, Query(alias="planVersionId")] = None,
    ) -> ApiReply[ReuseDirectory]:
        if len(request.query_params.getlist("planVersionId")) > 1:
            raise ProductError(422, "VALIDATION_FAILED", "请选择唯一的声线采集计划。")
        value = service.directory(access.session(request), child_id, plan_version_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @router.get("/collections/{collection_id}/voice-reuses")
    def samples(collection_id: UUID, request: Request, response: Response) -> ApiReply[ReusedSamples]:
        value = service.list(access.session(request), collection_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @router.post("/collections/{collection_id}/voice-reuses")
    def confirm(
        collection_id: UUID,
        body: ConfirmReuse,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[ReuseOutcome]:
        actor, key = access.write(request), operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        value = service.confirm(actor, collection_id, body, key, meta.request_id)
        meta.revision, meta.operation_id = value.collection_revision, str(key)
        meta.server_time = access.clock()
        return ApiReply(data=value, meta=meta)

    @router.delete("/collections/{collection_id}/voice-reuses/{reuse_id}", status_code=204)
    def remove(
        collection_id: UUID,
        reuse_id: UUID,
        body: RemoveReuse,
        request: Request,
        idempotency_key: Annotated[UUID, Header()],
    ) -> Response:
        actor, key = access.write(request), operation_key(request, idempotency_key)
        response = Response(status_code=204)
        meta = response_meta(response, access.clock)
        service.remove(actor, collection_id, reuse_id, body, key, meta.request_id)
        return response
