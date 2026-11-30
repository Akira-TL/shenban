from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import AwareDatetime

from shenban.product.access import ProductAccess
from shenban.product.audits.models import AuditFilters, AuditView
from shenban.product.audits.service import AuditService
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta


def mount_audits(router: APIRouter, access: ProductAccess) -> None:
    service = AuditService(access)

    @router.get("/audit-events")
    def audits(
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID | None, Header()] = None,
        resource_id: Annotated[UUID | None, Query(alias="resourceId")] = None,
        actor_id: Annotated[UUID | None, Query(alias="actorId")] = None,
        start: Annotated[AwareDatetime | None, Query()] = None,
        end: Annotated[AwareDatetime | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[AuditView, ...]]:
        session = access.session(request)
        selected = organization_selection(request, x_organization_id)
        filters = AuditFilters(resource_id=resource_id, actor_id=actor_id, start=start, end=end)
        page = service.list(session, selected, filters, limit=limit, cursor=cursor)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.events, meta=meta)
