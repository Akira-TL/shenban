from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.organizations.access import organization_selection
from shenban.product.overview.models import ChildOverview
from shenban.product.overview.service import ChildOverviewService, window_error
from shenban.product.reports.service import Reports
from shenban.product.responses import ApiReply, response_meta


def mount_overview(router: APIRouter, access: ProductAccess, reports: Reports) -> None:
    service = ChildOverviewService(access, reports)

    @router.get("/children/{child_id}/overview")
    def overview(
        child_id: UUID,
        request: Request,
        response: Response,
        start: date | None = None,
        end: date | None = None,
        timezone: Annotated[str | None, Query(max_length=128, min_length=1)] = None,
        x_organization_id: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[ChildOverview]:
        session = access.session(request)
        for field, parsed in (("start", start), ("end", end), ("timezone", timezone)):
            values = request.query_params.getlist(field)
            if len(values) > 1:
                raise window_error(field, "同一查询字段只能提供一次")
            if isinstance(parsed, date) and values != [parsed.isoformat()]:
                raise window_error(field, "日期须使用 YYYY-MM-DD 格式")
        org = organization_selection(request, x_organization_id)
        result = service.read(session, child_id, org, start, end, timezone)
        return ApiReply(data=result, meta=response_meta(response, lambda: result.updated_at))
