from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import AwareDatetime

from shenban.product.access import ProductAccess
from shenban.product.errors import ErrorResponse, ProductError
from shenban.product.expression_records.deletion import (
    ExpressionRecordRemovals,
    RecordRemovalAccepted,
    RemoveRecord,
)
from shenban.product.expression_records.models import Category, ExpressionRecord, RecordFilters, RecordPatch, Search
from shenban.product.expression_records.service import ExpressionRecords
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.responses import ApiReply, response_meta


def mount_expression_records(
    router: APIRouter, access: ProductAccess, media: RecordingMediaAccess
) -> ExpressionRecords:
    records = ExpressionRecords(access, media)

    @router.get("/children/{child_id}/expression-records")
    def list_records(
        child_id: UUID,
        request: Request,
        response: Response,
        category: Category | None = None,
        q: Annotated[Search, Query()] = "",
        start: date | AwareDatetime | None = None,
        end: date | AwareDatetime | None = None,
        cursor: Annotated[str | None, Query(max_length=4096)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ApiReply[tuple[ExpressionRecord, ...]]:
        actor = access.session(request)
        filters = RecordFilters(category=category, q=q, start=start, end=end)
        data, following = records.page(actor, child_id, filters, cursor, limit)
        meta = response_meta(response, access.clock)
        meta.next_cursor = following
        meta.has_more = following is not None
        return ApiReply(data=data, meta=meta)

    @router.get("/expression-records/{record_id}")
    def record(record_id: UUID, request: Request, response: Response) -> ApiReply[ExpressionRecord]:
        data = records.detail(access.session(request), record_id)
        return ApiReply(data=data, meta=response_meta(response, access.clock, revision=data.revision))

    @router.patch("/expression-records/{record_id}")
    def revise(
        record_id: UUID,
        body: RecordPatch,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[ExpressionRecord]:
        actor = access.write(request)
        meta = response_meta(response, access.clock)
        data = records.update(actor, record_id, body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = data.revision, str(idempotency_key), access.clock()
        return ApiReply(data=data, meta=meta)

    return records


def mount_expression_record_removals(
    router: APIRouter, access: ProductAccess, records: ExpressionRecords
) -> ExpressionRecordRemovals:
    removals = ExpressionRecordRemovals(records)

    @router.delete(
        "/expression-records/{record_id}",
        status_code=202,
        responses={
            404: {"model": ErrorResponse, "description": "没有当前账号可操作的表达记录"},
            409: {"model": ErrorResponse, "description": "当前记录版本或操作已变更"},
        },
    )
    def remove(
        record_id: UUID,
        body: RemoveRecord,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[RecordRemovalAccepted]:
        if len(request.headers.getlist("idempotency-key")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的操作编号。")
        actor = access.write(request)
        meta = response_meta(response, access.clock)
        value = removals.submit(actor, record_id, body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = 1, str(idempotency_key), access.clock()
        return ApiReply(data=value, meta=meta)

    return removals
