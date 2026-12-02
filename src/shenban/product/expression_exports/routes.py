from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.errors import ErrorResponse, ProductError
from shenban.product.expression_exports.models import CreateExport, ExportFile, ExportRequest
from shenban.product.expression_exports.service import ExpressionExports
from shenban.product.expression_exports.worker import maintain
from shenban.product.expression_records.service import ExpressionRecords
from shenban.product.responses import ApiReply, response_meta


def mount_expression_exports(router: APIRouter, access: ProductAccess, records: ExpressionRecords) -> None:
    service = ExpressionExports(access, records)
    wake = Event()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(target=maintain, args=(access, stop, wake), name="expression-exports", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            wake.set()
            await run_in_threadpool(worker.join)

    exports = APIRouter(lifespan=lifespan)

    @exports.post("/exports", status_code=202)
    def create(
        body: CreateExport, request: Request, response: Response, idempotency_key: Annotated[UUID, Header()]
    ) -> ApiReply[ExportRequest]:
        if len(request.headers.getlist("idempotency-key")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的操作编号。")
        session = access.write(request)
        meta = response_meta(response, access.clock)
        data = service.create(session, body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = data.revision, str(idempotency_key), access.clock()
        if data.status in ("queued", "running"):
            wake.set()
        return ApiReply(data=data, meta=meta)

    @exports.get("/exports/{export_id}")
    def status(export_id: UUID, request: Request, response: Response) -> ApiReply[ExportRequest]:
        data = service.status(access.session(request), export_id)
        return ApiReply(data=data, meta=response_meta(response, access.clock, revision=data.revision))

    @exports.get(
        "/exports/{export_id}/download",
        response_class=Response,
        responses={
            200: {
                "model": ExportFile,
                "description": "经过当前授权核验的 JSON 附件",
                "headers": {"Content-Disposition": {"schema": {"type": "string"}}},
            },
            404: {"model": ErrorResponse, "description": "没有当前账号可访问的导出申请"},
            409: {"model": ErrorResponse, "description": "尚无可下载的文件"},
            410: {"model": ErrorResponse, "description": "导出文件已到期"},
        },
    )
    def download(export_id: UUID, request: Request, response: Response) -> Response:
        session = access.session(request)
        meta = response_meta(response, access.clock)
        payload = service.download(session, export_id, meta.request_id)
        response.headers["Content-Disposition"] = f'attachment; filename="expression-records-{export_id}.json"'
        response.headers["X-Content-Type-Options"] = "nosniff"
        return Response(payload, media_type="application/json", headers=response.headers)

    router.include_router(exports)
