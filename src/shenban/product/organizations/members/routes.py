from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import FieldError, ProductError
from shenban.product.organizations.members.models import MemberFilters, MemberRole, MemberStatus, MemberView
from shenban.product.organizations.members.service import MemberService
from shenban.product.responses import ApiReply, response_meta


def mount_members(router: APIRouter, access: ProductAccess) -> None:
    service = MemberService(access)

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
        if len(request.headers.getlist("x-organization-id")) > 1:
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "一次请求只能选择一个机构",
                (FieldError(field="X-Organization-ID", code="INVALID_FIELD", message="请重新选择唯一的机构"),),
            )
        page = service.list(
            session,
            str(x_organization_id) if x_organization_id is not None else None,
            MemberFilters(q=q, role=role, status=status),
            limit=limit,
            cursor=cursor,
        )
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.members, meta=meta)
