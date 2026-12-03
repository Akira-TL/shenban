from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.organization_metrics.capabilities import CapabilityTrends, TherapistCapabilityTrends
from shenban.product.organization_metrics.models import OrganizationMetrics
from shenban.product.organization_metrics.service import OrganizationMetricsService
from shenban.product.organization_metrics.therapist import TherapistSummary, TherapistWorkspace
from shenban.product.organizations.access import organization_selection
from shenban.product.overview.service import window_error
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.responses import ApiReply, response_meta
from shenban.product.trends.models import Granularity


def mount_organization_metrics(router: APIRouter, access: ProductAccess) -> None:
    service = OrganizationMetricsService(access)

    @router.get("/organizations/{org_id}/metrics")
    def organization_metrics(
        org_id: UUID,
        start: date,
        end: date,
        request: Request,
        response: Response,
        group_id: Annotated[UUID | None, Query(alias="groupId")] = None,
        child_id: Annotated[UUID | None, Query(alias="childId")] = None,
        granularity: Granularity = "week",
        x_organization_id: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[OrganizationMetrics]:
        session = access.session(request)
        if organization_selection(request, x_organization_id) not in (None, str(org_id)):
            raise ProductError(403, "GRANT_DENIED", "所选机构与统计请求不一致。")
        for field in ("groupId", "childId", "start", "end", "granularity"):
            if len(request.query_params.getlist(field)) > 1:
                raise window_error(field, "同一查询字段只能提供一次。")
        for field, parsed in (("start", start), ("end", end)):
            if request.query_params.get(field) != parsed.isoformat():
                raise window_error(field, "日期须使用 YYYY-MM-DD 格式。")
        result = service.read(session, org_id, group_id, start, end, granularity, child_id=child_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock))


def therapist_scope(request: Request, org_id: UUID, selected: UUID | None) -> None:
    if organization_selection(request, selected) not in (None, str(org_id)):
        raise ProductError(403, "GRANT_DENIED", "所选机构与工作台请求不一致")
    for field in ("childId", "period"):
        if len(request.query_params.getlist(field)) > 1:
            raise window_error(field, "同一查询字段只能提供一次")


def mount_therapist_workspace(router: APIRouter, access: ProductAccess, media: RecordingMediaAccess) -> None:
    workspace = TherapistWorkspace(access, media)
    capabilities = TherapistCapabilityTrends(access)

    @router.get("/organizations/{org_id}/therapist-overview")
    def therapist_overview(
        org_id: UUID,
        request: Request,
        response: Response,
        child_id: Annotated[UUID | None, Query(alias="childId")] = None,
        period: Literal["7d", "30d"] = "7d",
        x_organization_id: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[TherapistSummary]:
        therapist_scope(request, org_id, x_organization_id)
        result = workspace.read(access.session(request), org_id, child_id, 7 if period == "7d" else 30)
        response.headers["Cache-Control"] = "no-store"
        return ApiReply(data=result, meta=response_meta(response, access.clock))

    @router.get("/organizations/{org_id}/therapist-capability-trends")
    def therapist_capability_trends(
        org_id: UUID,
        request: Request,
        response: Response,
        child_id: Annotated[UUID | None, Query(alias="childId")] = None,
        period: Literal["30d", "90d"] = "30d",
        x_organization_id: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[CapabilityTrends]:
        therapist_scope(request, org_id, x_organization_id)
        result = capabilities.read(access.session(request), org_id, child_id, 30 if period == "30d" else 90)
        response.headers["Cache-Control"] = "no-store"
        return ApiReply(data=result, meta=response_meta(response, access.clock))
