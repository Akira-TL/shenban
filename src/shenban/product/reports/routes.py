from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.organizations.access import organization_selection
from shenban.product.reports.models import (
    ReportFilters,
    ReportVersion,
    ReviewReport,
    SaveConclusion,
    SignReport,
    invalid_field,
)
from shenban.product.reports.service import Reports
from shenban.product.responses import ApiReply, response_meta

Organization = Annotated[UUID | None, Header(alias="X-Organization-ID")]
Operation = Annotated[UUID, Header(alias="Idempotency-Key")]


def org(request: Request, selected: UUID | None) -> UUID | None:
    result = organization_selection(request, selected)
    return UUID(result) if result is not None else None


def unique_operation(request: Request) -> None:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise invalid_field("Idempotency-Key", "请提供唯一的报告操作编号")


def mount_reports(router: APIRouter, access: ProductAccess) -> Reports:
    reports = Reports(access)

    @router.get("/children/{child_id}/reports")
    def child_reports(
        child_id: UUID,
        filters: Annotated[ReportFilters, Query()],
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[tuple[ReportVersion, ...]]:
        for field in ReportFilters.model_fields:
            if len(request.query_params.getlist(field)) > 1:
                raise invalid_field(field, "一次请求只能指定一个查询值")
        result = reports.list(access.session(request), org(request, org_id), child_id, filters)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = result.next_cursor, result.next_cursor is not None
        return ApiReply(data=result.versions, meta=meta)

    @router.get("/report-versions/{report_version_id}")
    def report_version(
        report_version_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[ReportVersion]:
        result = reports.read_version(access.session(request), org(request, org_id), report_version_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.revision))

    @router.get("/reports/{report_id}/draft")
    def report_draft(
        report_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[ReportVersion]:
        result = reports.draft(access.session(request), org(request, org_id), report_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.revision))

    @router.patch("/reports/{report_id}/draft")
    def save_report_draft(
        report_id: UUID,
        body: SaveConclusion,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[ReportVersion]:
        session = access.write(request)
        unique_operation(request)
        meta = response_meta(response, access.clock)
        result = reports.save(session, org(request, org_id), report_id, body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision, meta.server_time = str(idempotency_key), result.revision, access.clock()
        return ApiReply(data=result, meta=meta)

    @router.post("/reports/{report_id}/review")
    def review_report(
        report_id: UUID,
        body: ReviewReport,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[ReportVersion]:
        session = access.write(request)
        unique_operation(request)
        meta = response_meta(response, access.clock)
        result = reports.review(session, org(request, org_id), report_id, body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision, meta.server_time = str(idempotency_key), result.revision, access.clock()
        return ApiReply(data=result, meta=meta)

    @router.post("/reports/{report_id}/sign")
    def sign_report(
        report_id: UUID,
        body: SignReport,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[ReportVersion]:
        session = access.write(request)
        unique_operation(request)
        meta = response_meta(response, access.clock)
        result = reports.sign(session, org(request, org_id), report_id, body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision, meta.server_time = str(idempotency_key), result.revision, access.clock()
        return ApiReply(data=result, meta=meta)

    return reports
