from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.children.models import ConsentPurpose, ConsentView
from shenban.product.consents.issuance.models import ConsentContext, ConsentOperation, CreateConsent
from shenban.product.consents.issuance.service import ConsentIssuanceService
from shenban.product.responses import ApiReply, response_meta


def mount_consent_issuance(router: APIRouter, access: ProductAccess) -> None:
    service = ConsentIssuanceService(access.settings, access.clock)

    @router.get("/children/{child_id}/consents/context")
    def context(
        child_id: UUID, purpose: ConsentPurpose, request: Request, response: Response
    ) -> ApiReply[ConsentContext]:
        value = service.context(access.session(request), str(child_id), purpose)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.current_revision))

    @router.post("/children/{child_id}/consents", status_code=201)
    def create(
        child_id: UUID,
        body: CreateConsent,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[ConsentView]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        operation = service.create(session, str(child_id), body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision = operation.operation_id, operation.result.revision
        meta.server_time = access.clock()
        return ApiReply(data=operation.result, meta=meta)

    @router.get("/consent-operations/{operation_id}")
    def operation(
        operation_id: UUID, request: Request, response: Response, child_id: Annotated[UUID, Query(alias="childId")]
    ) -> ApiReply[ConsentOperation]:
        value = service.operation(access.session(request), str(child_id), str(operation_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock))
