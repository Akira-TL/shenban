from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import FieldError, ProductError
from shenban.product.organizations.access import organization_selection
from shenban.product.plans.models import CreateDraft, PlanListMeta, PlanListReply, PlanStatus, PlanVersion, ReplaceDraft
from shenban.product.plans.service import Plans
from shenban.product.plans.validation import PlanRoute
from shenban.product.responses import ApiReply, response_meta

Organization = Annotated[UUID | None, Header(alias="X-Organization-ID")]
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def require_unique_key(request: Request) -> None:
    if len(request.headers.getlist("idempotency-key")) != 1:
        error = FieldError(field="Idempotency-Key", code="INVALID_FIELD", message="请提供唯一的操作编号")
        raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的计划操作编号", (error,))


def mount_plans(router: APIRouter, access: ProductAccess) -> None:
    service = Plans(access)
    routes = APIRouter(route_class=PlanRoute)

    @routes.get("/children/{child_id}/plans")
    def plans(
        child_id: UUID,
        request: Request,
        response: Response,
        status: PlanStatus | None = None,
        cursor: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        org_id: Organization = None,
    ) -> PlanListReply:
        if any(len(request.query_params.getlist(name)) > 1 for name in ("status", "cursor", "limit")):
            raise ProductError(422, "VALIDATION_FAILED", "同一查询字段只能提供一次")
        session = access.session(request)
        data, context, following = service.list(
            session, child_id, organization_selection(request, org_id), status=status, cursor=cursor, limit=limit
        )
        meta = response_meta(response, access.clock)
        return PlanListReply(
            data=data,
            meta=PlanListMeta(
                request_id=meta.request_id,
                server_time=meta.server_time,
                next_cursor=following,
                has_more=following is not None,
                context=context,
            ),
        )

    @routes.post("/children/{child_id}/plans", status_code=201)
    def create_plan(
        child_id: UUID,
        body: CreateDraft,
        request: Request,
        response: Response,
        idempotency_key: IdempotencyKey,
        org_id: Organization = None,
    ) -> ApiReply[PlanVersion]:
        session = access.write(request)
        require_unique_key(request)
        meta = response_meta(response, access.clock)
        result = service.create(
            session, child_id, organization_selection(request, org_id), body, idempotency_key, meta.request_id
        )
        meta.operation_id, meta.revision, meta.server_time = str(idempotency_key), result.revision, access.clock()
        return ApiReply(data=result, meta=meta)

    @routes.put("/plans/{plan_id}/draft")
    def replace_plan(
        plan_id: UUID,
        body: ReplaceDraft,
        request: Request,
        response: Response,
        idempotency_key: IdempotencyKey,
        org_id: Organization = None,
    ) -> ApiReply[PlanVersion]:
        session = access.write(request)
        require_unique_key(request)
        meta = response_meta(response, access.clock)
        result = service.replace(
            session, plan_id, organization_selection(request, org_id), body, idempotency_key, meta.request_id
        )
        meta.operation_id, meta.revision, meta.server_time = str(idempotency_key), result.revision, access.clock()
        return ApiReply(data=result, meta=meta)

    router.include_router(routes)
