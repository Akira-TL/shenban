from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.organizations.access import organization_selection
from shenban.product.organizations.invitations.accept import MemberInvitationAcceptor
from shenban.product.organizations.invitations.create import MemberInvitationCreator
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    CreateMemberInvitation,
    InvitationAccepted,
    MemberInvitation,
    MemberInvitationContext,
    MemberInvitationOperation,
    RevokeInvitation,
)
from shenban.product.organizations.invitations.reads import MemberInvitationReads
from shenban.product.organizations.invitations.revoke import MemberInvitationRevoker
from shenban.product.responses import ApiReply, response_meta


def mount_member_invitations(router: APIRouter, access: ProductAccess) -> None:
    creator = MemberInvitationCreator(access)
    reads = MemberInvitationReads(access)
    acceptor = MemberInvitationAcceptor(access)
    revoker = MemberInvitationRevoker(access)

    @router.post("/ops/member-invitations/{invitation_id}/revoke")
    def revoke(
        invitation_id: UUID,
        body: RevokeInvitation,
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID | None, Header()] = None,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[MemberInvitation]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        result = revoker.revoke(
            session,
            organization_selection(request, x_organization_id),
            str(invitation_id),
            body,
            idempotency_key,
            meta.request_id,
        )
        meta.operation_id, meta.revision = result.operation_id, result.result.revision
        return ApiReply(data=result.result, meta=meta)

    @router.post("/invitations/{invitation_id}/accept")
    def accept(
        invitation_id: UUID,
        body: AcceptInvitation,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[InvitationAccepted]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        result = acceptor.accept(session, str(invitation_id), body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision = result.operation_id, result.invitation_revision
        return ApiReply(data=result, meta=meta)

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
