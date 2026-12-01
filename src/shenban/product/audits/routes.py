from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import AwareDatetime

from shenban.product.access import ProductAccess
from shenban.product.audits.details import AuditDetails
from shenban.product.audits.models import AuditDetail, AuditFilters, AuditView
from shenban.product.audits.service import AuditService
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta


def mount_audits(router: APIRouter, access: ProductAccess) -> None:
    service = AuditService(access)
    details = AuditDetails(access)

    @router.get("/audit-events/{audit_id}")
    def audit_detail(
        audit_id: UUID,
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID, Header()],
    ) -> ApiReply[AuditDetail]:
        session = access.session(request)
        selected = organization_selection(request, x_organization_id)
        value = details.read(session, str(selected), str(audit_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock))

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
