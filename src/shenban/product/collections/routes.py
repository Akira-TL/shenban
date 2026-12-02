from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.collections.models import CollectionDirectory, CollectionView, CreateCollection, DiscardCollection
from shenban.product.collections.plans.models import PlanKind
from shenban.product.collections.service import Collections
from shenban.product.errors import ProductError
from shenban.product.responses import ApiReply, response_meta


def operation_key(request: Request, key: UUID) -> UUID:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的采集操作编号。")
    return key


def mount_collections(router: APIRouter, access: ProductAccess) -> Collections:
    service = Collections(access)

    @router.get("/children/{child_id}/collection-plans")
    def plans(child_id: UUID, kind: PlanKind, request: Request, response: Response) -> ApiReply[CollectionDirectory]:
        if len(request.query_params.getlist("kind")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "请选择唯一的采集类型。")
        result = service.directory(access.session(request), child_id, kind)
        return ApiReply(data=result, meta=response_meta(response, access.clock))

    @router.get("/children/{child_id}/collections")
    def collections(
        child_id: UUID,
        request: Request,
        response: Response,
        kind: PlanKind | None = None,
        cursor: Annotated[str | None, Query(max_length=4096)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ApiReply[tuple[CollectionView, ...]]:
        if any(len(request.query_params.getlist(name)) > 1 for name in ("kind", "limit", "cursor")):
            raise ProductError(422, "VALIDATION_FAILED", "同一查询字段只能提供一次。")
        results, following = service.page(access.session(request), child_id, kind, cursor, limit)
        meta = response_meta(response, access.clock)
        meta.has_more = following is not None
        meta.next_cursor = following
        return ApiReply(data=results, meta=meta)

    @router.post("/children/{child_id}/collections", status_code=201)
    def start(
        child_id: UUID,
        body: CreateCollection,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[CollectionView]:
        actor = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        result = service.create(actor, child_id, body, key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = result.revision, str(key), access.clock()
        return ApiReply(data=result, meta=meta)

    @router.delete("/collections/{collection_id}")
    def discard(
        collection_id: UUID,
        body: DiscardCollection,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[CollectionView]:
        actor = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        result = service.discard(actor, collection_id, body, key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = result.revision, str(key), access.clock()
        return ApiReply(data=result, meta=meta)

    return service
