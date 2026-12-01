from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.organizations.access import organization_selection
from shenban.product.organizations.invitations.create import MemberInvitationCreator
from shenban.product.organizations.invitations.models import (
    CreatedMemberInvitation,
    CreateMemberInvitation,
    MemberInvitation,
    MemberInvitationContext,
    MemberInvitationOperation,
)
from shenban.product.organizations.invitations.reads import MemberInvitationReads
from shenban.product.responses import ApiReply, response_meta


def mount_member_invitations(router: APIRouter, access: ProductAccess) -> None:
    creator = MemberInvitationCreator(access)
    reads = MemberInvitationReads(access)

    @router.get("/ops/member-invitations/context")
    def context(
        request: Request, response: Response, x_organization_id: Annotated[UUID | None, Header()] = None
    ) -> ApiReply[MemberInvitationContext]:
        session = access.session(request)
        value = reads.context(session, organization_selection(request, x_organization_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @router.get("/ops/member-invitations/{invitation_id}")
    def invitation(
        invitation_id: UUID,
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[MemberInvitation]:
        session = access.session(request)
        value = reads.invitation(session, organization_selection(request, x_organization_id), str(invitation_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @router.get("/member-invitation-operations/{operation_id}")
    def operation(
        operation_id: UUID, request: Request, response: Response, org_id: Annotated[UUID, Query(alias="orgId")]
    ) -> ApiReply[MemberInvitationOperation]:
        session = access.session(request)
        value = reads.operation(session, str(org_id), str(operation_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @router.post("/ops/members", status_code=201)
    def create(
        body: CreateMemberInvitation,
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID | None, Header()] = None,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[CreatedMemberInvitation]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        operation = creator.create(
            session, organization_selection(request, x_organization_id), body, idempotency_key, meta.request_id
        )
        meta.operation_id, meta.revision = operation.operation_id, operation.result.revision
        return ApiReply(data=operation.result, meta=meta)
