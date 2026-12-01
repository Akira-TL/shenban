from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import FieldError, ProductError
from shenban.product.organizations.access import organization_selection
from shenban.product.organizations.members.models import MemberView
from shenban.product.organizations.mutations.models import MemberMutationOperation, PatchMember
from shenban.product.organizations.mutations.service import MemberMutations
from shenban.product.responses import ApiReply, response_meta


def mount_member_mutations(router: APIRouter, access: ProductAccess) -> None:
    service = MemberMutations(access)

    @router.get("/ops/members/{membership_id}")
    def member(
        membership_id: UUID,
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID, Header()],
    ) -> ApiReply[MemberView]:
        session = access.session(request)
        org_id = organization_selection(request, x_organization_id)
        value = service.member(session, str(org_id), str(membership_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @router.get("/member-operations/{operation_id}")
    def operation(
        operation_id: UUID, request: Request, response: Response, org_id: Annotated[UUID, Query(alias="orgId")]
    ) -> ApiReply[MemberMutationOperation]:
        session = access.session(request)
        if len(request.query_params.getlist("orgId")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "一次恢复只能选择一个机构")
        value = service.operation(session, str(org_id), str(operation_id))
        meta = response_meta(response, access.clock, revision=value.result.revision)
        meta.operation_id = value.operation_id
        return ApiReply(data=value, meta=meta)

    @router.patch("/ops/members/{membership_id}")
    def change(
        membership_id: UUID,
        body: PatchMember,
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID, Header()],
        idempotency_key: Annotated[str | None, Header()] = None,
        if_match: Annotated[str | None, Header()] = None,
    ) -> ApiReply[MemberView]:
        session = access.write(request)
        org_id = organization_selection(request, x_organization_id)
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
        value = service.mutate(session, str(org_id), str(membership_id), body, idempotency_key, meta.request_id)
        meta.server_time = access.clock()
        meta.operation_id, meta.revision = value.operation_id, value.result.revision
        return ApiReply(data=value.result, meta=meta)
