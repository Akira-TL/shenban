from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import FieldError, ProductError
from shenban.product.families.members.models import FamilyMember
from shenban.product.families.members.service import FamilyMembers
from shenban.product.responses import ApiReply, response_meta


def mount_family_members(router: APIRouter, access: ProductAccess) -> None:
    service = FamilyMembers(access)

    @router.get("/children/{child_id}/family-members")
    def family_members(
        child_id: UUID,
        request: Request,
        response: Response,
        include_history: Annotated[bool, Query(alias="includeHistory")] = False,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[FamilyMember, ...]]:
        for field in ("includeHistory", "limit", "cursor"):
            if len(request.query_params.getlist(field)) > 1:
                raise ProductError(
                    422,
                    "VALIDATION_FAILED",
                    "每次读取只能选择一组历史及分页参数",
                    (FieldError(field=field, code="INVALID_FIELD", message="请勿重复提供此参数"),),
                )
        session = access.session(request)
        page = service.list(session, str(child_id), include_history=include_history, limit=limit, cursor=cursor)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.members, meta=meta)
