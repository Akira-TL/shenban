from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, FastAPI, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.errors import ErrorResponse, ProductError
from shenban.product.expression_exports.models import CreateExport, ExportFile, ExportRequest
from shenban.product.expression_exports.service import ExpressionExports
from shenban.product.expression_exports.worker import maintain
from shenban.product.expression_records.service import ExpressionRecords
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


def selected_org(request: Request, org: UUID | None) -> UUID | None:
    selected = organization_selection(request, org)
    return UUID(selected) if selected is not None else None


def mount_expression_exports(
    router: APIRouter, access: ProductAccess, records: ExpressionRecords, reports: Reports
) -> None:
    service = ExpressionExports(access, records)
    report_service = ReportExports(reports)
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
        body: Annotated[CreateExport | CreateReportExport, Body(discriminator="resource_type")],
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
        org_id: Organization = None,
    ) -> ApiReply[ExportRequest | ReportExportRequest]:
        if len(request.headers.getlist("idempotency-key")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的操作编号。")
        session = access.write(request)
        meta = response_meta(response, access.clock)
        data: ExportRequest | ReportExportRequest
        if isinstance(body, CreateReportExport):
            data = report_service.create(session, body, selected_org(request, org_id), idempotency_key, meta.request_id)
            pending = wake_reports
        else:
            data = service.create(session, body, idempotency_key, meta.request_id)
            pending = wake
        meta.revision, meta.operation_id, meta.server_time = data.revision, str(idempotency_key), access.clock()
        if data.status in ("queued", "running"):
            pending.set()
        return ApiReply(data=data, meta=meta)

    @exports.get("/exports/{export_id}")
    def status(
        export_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[ExportRequest | ReportExportRequest]:
        session = access.session(request)
        data = report_service.status(session, export_id, selected_org(request, org_id)) or service.status(
            session, export_id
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
                "model": ExportFile | ReportExportFile,
                "description": "经过当前授权核验的 JSON 或 PDF 附件",
                "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
                "headers": {"Content-Disposition": {"schema": {"type": "string"}}},
            },
            404: {"model": ErrorResponse, "description": "没有当前账号可访问的导出申请"},
            409: {"model": ErrorResponse, "description": "尚无可下载的文件"},
            410: {"model": ErrorResponse, "description": "导出文件已到期"},
        },
    )
    def download(export_id: UUID, request: Request, response: Response, org_id: Organization = None) -> Response:
        session = access.session(request)
        meta = response_meta(response, access.clock)
        report_file = report_service.download(session, export_id, selected_org(request, org_id), meta.request_id)
        if report_file is None:
            payload = service.download(session, export_id, meta.request_id)
            filename, media_type = f"expression-records-{export_id}.json", "application/json"
        else:
            payload = report_file.payload
            filename = f"assessment-report-{export_id}.{report_file.format}"
            media_type = "application/pdf" if report_file.format == "pdf" else "application/json"
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        response.headers["X-Content-Type-Options"] = "nosniff"
        return Response(payload, media_type=media_type, headers=response.headers)

    router.include_router(exports)
