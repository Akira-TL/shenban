from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.organizations.access import organization_selection
from shenban.product.organizations.members.models import (
    MemberFilters,
    MemberRole,
    MemberStatus,
    MemberSummary,
    MemberView,
    OrganizationChoice,
)
from shenban.product.organizations.members.service import MemberService
from shenban.product.organizations.members.workspace import MemberWorkspace
from shenban.product.responses import ApiReply, response_meta


def mount_members(router: APIRouter, access: ProductAccess) -> None:
    service = MemberService(access)
    workspace = MemberWorkspace(access)

    @router.get("/ops/member-organizations")
    def organizations(
        request: Request,
        response: Response,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[OrganizationChoice, ...]]:
        session = access.session(request)
        page = workspace.organizations(session, limit=limit, cursor=cursor)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.organizations, meta=meta)

    @router.get("/ops/members/summary")
    def summary(
        request: Request, response: Response, x_organization_id: Annotated[UUID | None, Header()] = None
    ) -> ApiReply[MemberSummary]:
        session = access.session(request)
        value = workspace.summary(session, organization_selection(request, x_organization_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @router.get("/ops/members")
    def members(
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID | None, Header()] = None,
        q: Annotated[str, Query(max_length=100)] = "",
        role: MemberRole | None = None,
        status: MemberStatus | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[MemberView, ...]]:
        session = access.session(request)
        page = service.list(
            session,
            organization_selection(request, x_organization_id),
            MemberFilters(q=q, role=role, status=status),
            limit=limit,
            cursor=cursor,
        )
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.members, meta=meta)
