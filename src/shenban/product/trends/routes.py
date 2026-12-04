from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.organizations.access import organization_selection
from shenban.product.overview.models import MetricKey
from shenban.product.overview.service import window_error
from shenban.product.reports.service import Reports
from shenban.product.responses import ApiReply, response_meta
from shenban.product.trends.models import ChildTrends, Granularity
from shenban.product.trends.service import ChildTrendsService


def mount_trends(router: APIRouter, access: ProductAccess, reports: Reports) -> None:
    service = ChildTrendsService(access, reports)

    @router.get("/children/{child_id}/trends")
    def trends(
        child_id: UUID,
        request: Request,
        response: Response,
        start: date | None = None,
        end: date | None = None,
        granularity: Granularity = "day",
        metric_keys: Annotated[list[MetricKey] | None, Query(alias="metricKeys")] = None,
        report_version_id: Annotated[UUID | None, Query(alias="reportVersionId")] = None,
        x_organization_id: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[ChildTrends]:
        session = access.session(request)
        for field, parsed in (
            ("start", start),
            ("end", end),
            ("granularity", granularity),
            ("reportVersionId", report_version_id),
        ):
            values = request.query_params.getlist(field)
            if len(values) > 1:
                raise window_error(field, "同一查询字段只能提供一次")
            if isinstance(parsed, date) and values != [parsed.isoformat()]:
                raise window_error(field, "日期须使用 YYYY-MM-DD 格式")
        keys = tuple(metric_keys or ())
        if len(keys) != len(set(keys)):
            raise window_error("metricKeys", "同一统计指标只能选择一次")
        organization = organization_selection(request, x_organization_id)
        data = service.read(
            session,
            child_id,
            organization,
            start=start,
            end=end,
            granularity=granularity,
            keys=keys,
            report_version_id=report_version_id,
        )
        return ApiReply(data=data, meta=response_meta(response, lambda: data.updated_at))
