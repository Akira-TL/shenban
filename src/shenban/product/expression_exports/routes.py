from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, FastAPI, Header, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.errors import ErrorResponse, ProductError
from shenban.product.expression_exports.models import CreateExport, ExportFile, ExportRequest
from shenban.product.expression_exports.service import ExpressionExports
from shenban.product.expression_exports.worker import maintain
from shenban.product.expression_records.service import ExpressionRecords
from shenban.product.ops_monitoring.exports import CreateLogExport, ExportLogs, ExportProjection, LogExport
from shenban.product.ops_monitoring.exports import mount_ops_log_exports
from shenban.product.organization_metrics.exports import OrganizationExports
from shenban.product.organization_metrics.exports_models import (
    CreateOrganizationExport,
    OrganizationExportFile,
    OrganizationExportReceipt,
)
from shenban.product.organization_metrics.service import OrganizationMetricsService
from shenban.product.organizations.access import organization_selection
from shenban.product.report_exports.models import (
    CreateReportExport,
    ReportExportFile,
    ReportExportOptions,
    ReportExportRequest,
)
from shenban.product.report_exports.service import ReportExports
from shenban.product.report_exports.worker import maintain as maintain_report_exports
from shenban.product.reports.service import Reports
from shenban.product.responses import ApiReply, response_meta

Organization = Annotated[UUID | None, Header(alias="X-Organization-ID")]
OrganizationQuery = Annotated[UUID | None, Query(alias="orgId")]
NewExport = CreateExport | CreateReportExport | CreateOrganizationExport | CreateLogExport
ExportReceipt = ExportRequest | ReportExportRequest | OrganizationExportReceipt | LogExport


def selected_org(request: Request, org: UUID | None) -> UUID | None:
    selected = organization_selection(request, org)
    return UUID(selected) if selected is not None else None


def file_organization(request: Request, org: UUID | None, query: UUID | None) -> UUID | None:
    chosen = selected_org(request, org)
    if len(request.query_params.getlist("orgId")) > 1 or (chosen is not None and query not in (None, chosen)):
        raise ProductError(422, "VALIDATION_FAILED", "请为这份文件选择唯一的机构")
    return chosen if chosen is not None else query


def mount_expression_exports(
    router: APIRouter, access: ProductAccess, records: ExpressionRecords, reports: Reports
) -> None:
    service = ExpressionExports(access, records)
    report_service = ReportExports(reports)
    organization_service = OrganizationExports(OrganizationMetricsService(access))
    log_service = mount_ops_log_exports(router, access)
    wake = Event()
    wake_reports = Event()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(target=maintain, args=(access, stop, wake), name="expression-exports", daemon=True)
        reports_worker = Thread(
            target=maintain_report_exports,
            args=(report_service, stop, wake_reports),
            name="report-exports",
            daemon=True,
        )
        worker.start()
        reports_worker.start()
        try:
            yield
        finally:
            stop.set()
            wake.set()
            wake_reports.set()
            await run_in_threadpool(worker.join)
            await run_in_threadpool(reports_worker.join)

    exports = APIRouter(lifespan=lifespan)

    @exports.post("/exports", status_code=202)
    def create(
        body: Annotated[NewExport, Body(discriminator="resource_type")],
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
        org_id: Organization = None,
    ) -> ApiReply[ExportReceipt]:
        if len(request.headers.getlist("idempotency-key")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的操作编号。")
        session = access.write(request)
        meta = response_meta(response, access.clock)
        data: ExportReceipt
        pending: Event | None = None
        if isinstance(body, CreateReportExport):
            data = report_service.create(session, body, selected_org(request, org_id), idempotency_key, meta.request_id)
            pending = wake_reports
        elif isinstance(body, CreateOrganizationExport):
            data = organization_service.create(
                session, body, selected_org(request, org_id), idempotency_key, meta.request_id
            )
        elif isinstance(body, CreateLogExport):
            chosen = selected_org(request, org_id)
            data = log_service.create(
                session,
                str(chosen) if chosen is not None else None,
                ExportLogs(filters=body.filters, purpose=body.purpose),
                idempotency_key,
                meta.request_id,
            )
        else:
            data = service.create(session, body, idempotency_key, meta.request_id)
            pending = wake
        meta.revision, meta.operation_id, meta.server_time = data.revision, str(idempotency_key), access.clock()
        if pending is not None and data.status in ("queued", "running"):
            pending.set()
        return ApiReply(data=data, meta=meta)

    @exports.get("/exports/{export_id}")
    def status(
        export_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
        org_query: OrganizationQuery = None,
    ) -> ApiReply[ExportReceipt]:
        session = access.session(request)
        org = file_organization(request, org_id, org_query)
        data = (
            report_service.status(session, export_id, org)
            or organization_service.status(session, export_id, org)
            or log_service.status(session, str(org) if org is not None else None, export_id)
            or service.status(session, export_id)
        )
        return ApiReply(data=data, meta=response_meta(response, access.clock, revision=data.revision))

    @exports.get("/report-versions/{report_version_id}/export-options")
    def report_export_options(
        report_version_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[ReportExportOptions]:
        data = report_service.options(access.session(request), report_version_id, selected_org(request, org_id))
        return ApiReply(data=data, meta=response_meta(response, access.clock))

    @exports.get(
        "/exports/{export_id}/download",
        response_class=Response,
        responses={
            200: {
                "model": ExportFile | ReportExportFile | OrganizationExportFile | ExportProjection,
                "description": "经过当前授权核验的 JSON 或 PDF 附件",
                "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
                "headers": {"Content-Disposition": {"schema": {"type": "string"}}},
            },
            404: {"model": ErrorResponse, "description": "没有当前账号可访问的导出申请"},
            409: {"model": ErrorResponse, "description": "尚无可下载的文件"},
            410: {"model": ErrorResponse, "description": "导出文件已到期"},
        },
    )
    def download(
        export_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
        org_query: OrganizationQuery = None,
    ) -> Response:
        session = access.session(request)
        meta = response_meta(response, access.clock)
        org = file_organization(request, org_id, org_query)
        report_file = report_service.download(session, export_id, org, meta.request_id)
        media_type = "application/json"
        if report_file is not None:
            payload = report_file.payload
            filename = f"assessment-report-{export_id}.{report_file.format}"
            if report_file.format == "pdf":
                media_type = "application/pdf"
        else:
            summary = organization_service.download(session, export_id, org, meta.request_id)
            if summary is not None:
                payload, filename = summary, f"organization-training-{export_id}.json"
            elif log_service.belongs(session, export_id):
                contents = log_service.download(session, str(org) if org else None, export_id, meta.request_id)
                payload, filename = contents.encode(), f"operation-logs-{export_id}.json"
            else:
                payload = service.download(session, export_id, meta.request_id)
                filename = f"expression-records-{export_id}.json"
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return Response(payload, media_type=media_type, headers=response.headers)

    router.include_router(exports)
