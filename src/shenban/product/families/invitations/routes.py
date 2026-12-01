from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.families.invitations.create import FamilyInvitationCreator
from shenban.product.families.invitations.models import FamilyRole
from shenban.product.families.invitations.reads import FamilyInvitationReads
from shenban.product.families.invitations.resources import (
    CreatedFamilyInvitation,
    CreateFamilyInvitation,
    FamilyInvitationContextView,
    FamilyInvitationFilters,
    FamilyInvitationOperation,
    FamilyInvitationStatus,
    FamilyInvitationView,
)
from shenban.product.responses import ApiReply, response_meta


def mount_family_invitations(router: APIRouter, access: ProductAccess) -> None:
    creator, reads = FamilyInvitationCreator(access), FamilyInvitationReads(access)

    @router.post("/family-invitations", status_code=201)
    def create(
        body: CreateFamilyInvitation,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[CreatedFamilyInvitation]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        result = creator.create(session, body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id = result.result.revision, result.operation_id
        meta.server_time = access.clock()
        return ApiReply(data=result.result, meta=meta)

    @router.get("/children/{child_id}/family-invitation-context")
    def context(child_id: UUID, request: Request, response: Response) -> ApiReply[FamilyInvitationContextView]:
        data = reads.context(access.session(request), str(child_id))
        return ApiReply(data=data, meta=response_meta(response, access.clock))

    @router.get("/children/{child_id}/family-invitations")
    def invitations(
        child_id: UUID,
        request: Request,
        response: Response,
        q: Annotated[str, Query(max_length=100)] = "",
        role: FamilyRole | None = None,
        status: FamilyInvitationStatus | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[FamilyInvitationView, ...]]:
        page = reads.list(
            access.session(request),
            str(child_id),
            FamilyInvitationFilters(q=q, role=role, status=status),
            limit=limit,
            cursor=cursor,
        )
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.invitations, meta=meta)

    @router.get("/children/{child_id}/family-invitations/{invitation_id}")
    def invitation(
        child_id: UUID, invitation_id: UUID, request: Request, response: Response
    ) -> ApiReply[FamilyInvitationView]:
        data = reads.invitation(access.session(request), str(child_id), str(invitation_id))
        return ApiReply(data=data, meta=response_meta(response, access.clock, revision=data.revision))

    @router.get("/children/{child_id}/family-invitation-operations/{operation_id}")
    def operation(
        child_id: UUID, operation_id: UUID, request: Request, response: Response
    ) -> ApiReply[FamilyInvitationOperation]:
        data = reads.operation(access.session(request), str(child_id), str(operation_id))
        meta = response_meta(response, access.clock, revision=data.result.revision)
        meta.operation_id = data.operation_id
        return ApiReply(data=data, meta=meta)
