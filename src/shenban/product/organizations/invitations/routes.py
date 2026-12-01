from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import FieldError, ProductError
from shenban.product.families.invitation_acceptance.models import FamilyInvitationAccepted
from shenban.product.invitations.dispatch import accept_invitation, read_acceptance_operation
from shenban.product.organizations.access import organization_selection
from shenban.product.organizations.invitations.accept import MemberInvitationAcceptor
from shenban.product.organizations.invitations.acceptance_reads import MemberInvitationAcceptanceReads
from shenban.product.organizations.invitations.create import MemberInvitationCreator
from shenban.product.organizations.invitations.listing.models import InvitationFilters
from shenban.product.organizations.invitations.listing.service import MemberInvitationListing
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    CreateMemberInvitation,
    InvitationAccepted,
    InvitationStatus,
    MemberInvitation,
    MemberInvitationContext,
    MemberInvitationOperation,
    RevokeInvitation,
)
from shenban.product.organizations.invitations.reads import MemberInvitationReads
from shenban.product.organizations.invitations.revoke import MemberInvitationRevoker
from shenban.product.organizations.members.models import MemberRole
from shenban.product.responses import ApiReply, response_meta


def mount_member_invitations(router: APIRouter, access: ProductAccess) -> None:
    creator = MemberInvitationCreator(access)
    reads = MemberInvitationReads(access)
    acceptor = MemberInvitationAcceptor(access)
    acceptance_reads = MemberInvitationAcceptanceReads(access)
    revoker = MemberInvitationRevoker(access)
    listing = MemberInvitationListing(access)

    @router.get("/ops/member-invitations")
    def invitations(
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID | None, Header()] = None,
        q: Annotated[str, Query(max_length=100)] = "",
        role: MemberRole | None = None,
        status: InvitationStatus | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[MemberInvitation, ...]]:
        session = access.session(request)
        page = listing.list(
            session,
            organization_selection(request, x_organization_id),
            InvitationFilters(q=q, role=role, status=status),
            limit=limit,
            cursor=cursor,
        )
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.invitations, meta=meta)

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
        meta.server_time = access.clock()
        meta.operation_id, meta.revision = result.operation_id, result.result.revision
        return ApiReply(data=result.result, meta=meta)

    @router.post("/invitations/{invitation_id}/accept")
    def accept(
        invitation_id: UUID,
        body: AcceptInvitation,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[InvitationAccepted | FamilyInvitationAccepted]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        result = accept_invitation(
            access, acceptor, session, str(invitation_id), body, idempotency_key, meta.request_id
        )
        meta.server_time = access.clock()
        meta.operation_id, meta.revision = result.operation_id, result.invitation_revision
        return ApiReply(data=result, meta=meta)

    @router.get("/invitation-acceptance-operations/{operation_id}")
    def acceptance_operation(
        operation_id: UUID,
        request: Request,
        response: Response,
        invitation_id: Annotated[UUID, Query(alias="invitationId")],
    ) -> ApiReply[InvitationAccepted | FamilyInvitationAccepted]:
        if len(request.query_params.getlist("invitationId")) != 1:
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "一次请求只能选择一个邀请",
                (FieldError(field="invitationId", code="INVALID_FIELD", message="请指定唯一的邀请"),),
            )
        session = access.session(request)
        result = read_acceptance_operation(access, acceptance_reads, session, str(invitation_id), str(operation_id))
        meta = response_meta(response, access.clock, revision=result.invitation_revision)
        meta.operation_id = result.operation_id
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
        meta.server_time = access.clock()
        meta.operation_id, meta.revision = operation.operation_id, operation.result.revision
        return ApiReply(data=operation.result, meta=meta)
