from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.organizations.access import organization_selection
from shenban.product.plan_batches.models import (
    Accepted,
    BatchDetail,
    BatchPreview,
    BatchSummary,
    PublishBatch,
    RetryBatch,
    RetryPreview,
    Selection,
    WithdrawBatch,
)
from shenban.product.plan_batches.service import Batches
from shenban.product.plans.validation import IdempotencyKey, Organization, PlanRoute, require_unique_key
from shenban.product.responses import ApiReply, response_meta


def selected_organization(request: Request, organization: UUID | None) -> str:
    selected = organization_selection(request, organization)
    if selected is None:
        raise ProductError(422, "VALIDATION_FAILED", "请选择训练计划批次所属的机构")
    return selected


def mount_plan_batches(router: APIRouter, access: ProductAccess) -> None:
    service = Batches(access)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(target=service.execution.maintain, args=(stop,), name="plan-batch-dispatch", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            await run_in_threadpool(worker.join)

    routes = APIRouter(prefix="/plan-batches", route_class=PlanRoute, lifespan=lifespan)

    @routes.post("/preview")
    def preview(
        body: Selection, request: Request, response: Response, key: IdempotencyKey, org_id: Organization = None
    ) -> ApiReply[BatchPreview]:
        require_unique_key(request)
        org = selected_organization(request, org_id)
        result = service.preview(access.write(request), org, body, key)
        meta = response_meta(response, access.clock)
        meta.operation_id = str(key)
        return ApiReply(data=result, meta=meta)

    @routes.post("", status_code=202)
    def publish(
        body: PublishBatch,
        request: Request,
        response: Response,
        key: IdempotencyKey,
        org_id: Organization = None,
    ) -> ApiReply[Accepted]:
        require_unique_key(request)
        org = selected_organization(request, org_id)
        session = access.write(request)
        meta = response_meta(response, access.clock)
        meta.operation_id = str(key)
        receipt = service.publish(session, org, body, key, meta.request_id)
        return ApiReply(data=receipt, meta=meta)

    @routes.get("")
    def history(
        request: Request,
        response: Response,
        org_id: Organization = None,
        group_id: Annotated[UUID | None, Query(alias="groupId")] = None,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ApiReply[tuple[BatchSummary, ...]]:
        if any(len(request.query_params.getlist(key)) > 1 for key in ("groupId", "cursor", "limit")):
            raise ProductError(422, "VALIDATION_FAILED", "每个列表筛选参数只能出现一次")
        org = selected_organization(request, org_id)
        page, following = service.history(access.session(request), org, group_id, cursor, limit)
        meta = response_meta(response, access.clock)
        meta.next_cursor = following
        meta.has_more = following is not None
        return ApiReply(data=page, meta=meta)

    @routes.get("/{batch_id}")
    def batch(
        batch_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[BatchDetail]:
        org = selected_organization(request, org_id)
        data = service.read(access.session(request), org, batch_id)
        return ApiReply(data=data, meta=response_meta(response, access.clock, revision=data.revision))

    @routes.post("/{batch_id}/retry-preview")
    def retry_preview(
        batch_id: UUID,
        body: RetryPreview,
        request: Request,
        response: Response,
        key: IdempotencyKey,
        org_id: Organization = None,
    ) -> ApiReply[BatchPreview]:
        require_unique_key(request)
        org = selected_organization(request, org_id)
        data = service.retry_preview(access.write(request), org, batch_id, body, key)
        meta = response_meta(response, access.clock)
        meta.operation_id = str(key)
        return ApiReply(data=data, meta=meta)

    @routes.post("/{batch_id}/retry", status_code=202)
    def retry(
        batch_id: UUID,
        body: RetryBatch,
        request: Request,
        response: Response,
        key: IdempotencyKey,
        org_id: Organization = None,
    ) -> ApiReply[Accepted]:
        require_unique_key(request)
        org = selected_organization(request, org_id)
        session = access.write(request)
        meta = response_meta(response, access.clock)
        meta.operation_id = str(key)
        receipt = service.retry(session, org, batch_id, body, key, meta.request_id)
        return ApiReply(data=receipt, meta=meta)

    @routes.post("/{batch_id}/withdraw", status_code=202)
    def withdraw(
        batch_id: UUID,
        body: WithdrawBatch,
        request: Request,
        response: Response,
        key: IdempotencyKey,
        org_id: Organization = None,
    ) -> ApiReply[Accepted]:
        require_unique_key(request)
        org = selected_organization(request, org_id)
        session = access.write(request)
        meta = response_meta(response, access.clock)
        meta.operation_id = str(key)
        receipt = service.withdraw(session, org, batch_id, body, key, meta.request_id)
        return ApiReply(data=receipt, meta=meta)

    @routes.post("/{batch_id}/operations/{operation_id}/resume", status_code=202)
    def resume(
        batch_id: UUID,
        operation_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[Accepted]:
        org = selected_organization(request, org_id)
        session = access.write(request)
        receipt = service.resume(session, org, batch_id, operation_id)
        return ApiReply(data=receipt, meta=response_meta(response, access.clock))

    router.include_router(routes)
