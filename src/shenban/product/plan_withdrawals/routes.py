from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from uuid import UUID

from fastapi import APIRouter, FastAPI, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.organizations.access import organization_selection
from shenban.product.plan_withdrawals.models import WithdrawalAccepted, WithdrawalResult, WithdrawPlan
from shenban.product.plan_withdrawals.service import Withdrawals
from shenban.product.plan_withdrawals.worker import maintain
from shenban.product.plans.service import Plans
from shenban.product.plans.validation import IdempotencyKey, Organization, PlanRoute, require_unique_key
from shenban.product.responses import ApiReply, response_meta


def mount_withdrawals(router: APIRouter, access: ProductAccess, plans: Plans) -> None:
    service = Withdrawals(plans)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(target=maintain, args=(plans, stop), name="plan-withdrawal", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            await run_in_threadpool(worker.join)

    routes = APIRouter(route_class=PlanRoute, lifespan=lifespan)

    @routes.post("/plan-versions/{plan_version_id}/withdraw", status_code=202)
    def withdraw(
        plan_version_id: UUID,
        body: WithdrawPlan,
        request: Request,
        response: Response,
        idempotency_key: IdempotencyKey,
        org_id: Organization = None,
    ) -> ApiReply[WithdrawalAccepted]:
        require_unique_key(request)
        meta = response_meta(response, access.clock)
        result = service.request(
            access.write(request),
            plan_version_id,
            organization_selection(request, org_id),
            body,
            idempotency_key,
            meta.request_id,
        )
        meta.operation_id, meta.revision, meta.server_time = (
            str(idempotency_key),
            body.expected_revision,
            access.clock(),
        )
        return ApiReply(data=result, meta=meta)

    @routes.get("/plan-withdrawals/{withdrawal_id}")
    def withdrawal(
        withdrawal_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[WithdrawalResult]:
        result = service.read(access.session(request), withdrawal_id, organization_selection(request, org_id))
        return ApiReply(data=result, meta=response_meta(response, access.clock))

    router.include_router(routes)
