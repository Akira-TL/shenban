from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.organizations.access import organization_selection
from shenban.product.plans.models import DateField, PublicationReceipt, PublishPlan, PublishPreview
from shenban.product.plans.publication import Publications
from shenban.product.plans.service import Plans
from shenban.product.plans.validation import IdempotencyKey, Organization, require_unique_key
from shenban.product.responses import ApiReply, response_meta


def mount_publications(router: APIRouter, access: ProductAccess, plans: Plans) -> None:
    service = Publications(plans)

    @router.get("/plans/{plan_id}/publish-preview")
    def preview(
        plan_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
        effective_date: Annotated[DateField | None, Query(alias="effectiveDate")] = None,
    ) -> ApiReply[PublishPreview]:
        if len(request.query_params.getlist("effectiveDate")) > 1:
            raise ProductError(422, "VALIDATION_FAILED", "一次预览只能选择一个生效日")
        result = service.preview(
            access.session(request), plan_id, organization_selection(request, org_id), effective_date
        )
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.revision))

    @router.post("/plans/{plan_id}/publish", status_code=201)
    def publish_plan(
        plan_id: UUID,
        body: PublishPlan,
        request: Request,
        response: Response,
        idempotency_key: IdempotencyKey,
        org_id: Organization = None,
    ) -> ApiReply[PublicationReceipt]:
        require_unique_key(request)
        meta = response_meta(response, access.clock)
        result = service.publish(
            access.write(request),
            plan_id,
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
