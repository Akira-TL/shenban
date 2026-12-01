from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.families.invitation_revocations.models import (
    FamilyInvitationRevocationOperation,
    RevokeFamilyInvitation,
)
from shenban.product.families.invitation_revocations.service import FamilyInvitationRevocations
from shenban.product.families.invitations.resources import FamilyInvitationView
from shenban.product.responses import ApiReply, response_meta


def mount_family_invitation_revocations(router: APIRouter, access: ProductAccess) -> None:
    service = FamilyInvitationRevocations(access)

    @router.post("/children/{child_id}/family-invitations/{invitation_id}/revoke")
    def revoke(
        child_id: UUID,
        invitation_id: UUID,
        body: RevokeFamilyInvitation,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[FamilyInvitationView]:
        if len(request.headers.getlist("idempotency-key")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "一次撤回只能提供唯一的幂等UUID")
        session = access.write(request)
        meta = response_meta(response, access.clock)
        result = service.revoke(session, str(child_id), str(invitation_id), body, str(idempotency_key), meta.request_id)
        meta.server_time = access.clock()
        meta.operation_id, meta.revision = result.operation_id, result.result.revision
        return ApiReply(data=result.result, meta=meta)

    @router.get("/children/{child_id}/family-invitation-revocation-operations/{operation_id}")
    def operation(
        child_id: UUID,
        operation_id: UUID,
        request: Request,
        response: Response,
    ) -> ApiReply[FamilyInvitationRevocationOperation]:
        result = service.operation(access.session(request), str(child_id), str(operation_id))
        meta = response_meta(response, access.clock, revision=result.result.revision)
        meta.operation_id = result.operation_id
        return ApiReply(data=result, meta=meta)
