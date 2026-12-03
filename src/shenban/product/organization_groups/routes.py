from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.children.onboarding.service import require_key
from shenban.product.errors import FieldError, ProductError
from shenban.product.organization_groups.models import GroupView, OrganizationGroupList, SaveGroup
from shenban.product.organization_groups.service import OrganizationGroups
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta


def select_org(request: Request, org_id: UUID, header: UUID | None) -> str:
    selected = organization_selection(request, header)
    if selected is not None and selected != str(org_id):
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "请求路径与所选机构不一致",
            (FieldError(field="X-Organization-ID", code="INVALID_FIELD", message="请核对当前机构"),),
        )
    return str(org_id)


def mount_organization_groups(router: APIRouter, access: ProductAccess) -> None:
    service = OrganizationGroups(access)

    @router.get("/organizations/{org_id}/groups")
    def groups(
        org_id: UUID, request: Request, response: Response, x_organization_id: Annotated[UUID | None, Header()] = None
    ) -> ApiReply[OrganizationGroupList]:
        session = access.session(request)
        value = service.list(session, select_org(request, org_id, x_organization_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @router.put("/organizations/{org_id}/groups/{group_id}", responses={201: {"model": ApiReply[GroupView]}})
    def save_group(
        org_id: UUID,
        group_id: UUID,
        body: SaveGroup,
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID | None, Header()] = None,
        idempotency_key: Annotated[str | None, Header()] = None,
        if_match: Annotated[str | None, Header()] = None,
    ) -> ApiReply[GroupView]:
        session = access.write(request)
        selected = select_org(request, org_id, x_organization_id)
        if len(request.headers.getlist("idempotency-key")) > 1:
            raise ProductError(422, "VALIDATION_FAILED", "一次提交只能提供一个幂等键")
        if if_match is not None and (
            len(request.headers.getlist("if-match")) != 1
            or if_match not in (str(body.expected_revision), f'"{body.expected_revision}"')
        ):
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "版本条件必须与提交版本一致",
                (FieldError(field="expectedRevision", code="INVALID_FIELD", message="请核对版本条件"),),
            )
        meta = response_meta(response, access.clock)
        saved = service.save(session, selected, group_id, body, require_key(idempotency_key), meta.request_id)
        meta.operation_id, meta.revision, meta.server_time = saved.operation_id, saved.result.revision, access.clock()
        if body.expected_revision == 0:
            response.status_code = 201
        return ApiReply(data=saved.result, meta=meta)
