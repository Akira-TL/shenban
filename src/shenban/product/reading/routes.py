from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.reading.models import ProgressWrite, ReadingProgress, ShelfBook
from shenban.product.reading.shelf import shelf
from shenban.product.reading.store import ReadingStore
from shenban.product.responses import ApiReply, response_meta


def mount_reading(router: APIRouter, access: ProductAccess) -> None:
    store = ReadingStore(access)

    @router.get("/children/{child_id}/bookshelf")
    def my_books(
        child_id: UUID,
        request: Request,
        response: Response,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[ShelfBook, ...]]:
        session = access.session(request)
        if any(k not in ("cursor", "limit") or len(request.query_params.getlist(k)) != 1 for k in request.query_params):
            raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的书架分页参数")
        books, token = shelf(store, session, child_id, limit, cursor)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = token, token is not None
        return ApiReply(data=books, meta=meta)

    @router.get("/children/{child_id}/reading-progress/{book_version_id}")
    def read(child_id: UUID, book_version_id: UUID, request: Request, response: Response) -> ApiReply[ReadingProgress]:
        result, expires_at = store.read(access.session(request), child_id, book_version_id)
        response.headers["X-Reading-Cache-Until"] = expires_at.isoformat()
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.revision))

    @router.put("/children/{child_id}/reading-progress/{book_version_id}")
    def save(
        child_id: UUID,
        book_version_id: UUID,
        body: ProgressWrite,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[ReadingProgress]:
        session = access.write(request)
        if len(request.headers.getlist("idempotency-key")) > 1:
            raise ProductError(422, "VALIDATION_FAILED", "一次保存只能使用一个提交标识")
        meta = response_meta(response, access.clock)
        result = store.save(session, child_id, book_version_id, body, idempotency_key, meta.request_id)
        meta.server_time, meta.revision = access.clock(), result.revision
        meta.operation_id = str(idempotency_key) if idempotency_key else None
        return ApiReply(data=result, meta=meta)
