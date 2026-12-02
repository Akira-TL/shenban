from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from shenban.product.collections.routes import operation_key
from shenban.product.recognition_profiles.models import ProfileSummary, RecognitionProfile, SetProfileActive
from shenban.product.recognition_profiles.service import Profiles
from shenban.product.responses import ApiReply, response_meta


def mount_profiles(router: APIRouter, service: Profiles) -> None:
    access = service.access

    @router.get("/children/{child_id}/recognition-profile")
    def recognition_profile(
        child_id: UUID,
        request: Request,
        response: Response,
        org_id: Annotated[UUID | None, Header(alias="X-Organization-ID")] = None,
    ) -> ApiReply[RecognitionProfile | ProfileSummary | None]:
        result = service.read(access.session(request), child_id, org_id)
        return ApiReply(
            data=result,
            meta=response_meta(response, access.clock, revision=result.revision if result is not None else None),
        )

    @router.patch("/children/{child_id}/recognition-profile")
    def set_profile_active(
        child_id: UUID,
        body: SetProfileActive,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[RecognitionProfile]:
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        result = service.update(session, child_id, body, key, meta.request_id)
        meta.operation_id, meta.revision, meta.server_time = str(key), result.revision, access.clock()
        return ApiReply(data=result, meta=meta)
