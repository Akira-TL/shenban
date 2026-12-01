from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.grants.models import (
    GrantContext,
    GrantManagementContext,
    GrantOperation,
    GrantView,
    SaveGrant,
    SubjectType,
)
from shenban.product.grants.service import GrantService
from shenban.product.responses import ApiReply, response_meta


def mount_grants(router: APIRouter, access: ProductAccess) -> None:
    service = GrantService(access.settings, access.clock)

    @router.get("/children/{child_id}/grant-management-context")
    def management_context(child_id: UUID, request: Request, response: Response) -> ApiReply[GrantManagementContext]:
        data = service.management_context(access.session(request), str(child_id))
        return ApiReply(data=data, meta=response_meta(response, access.clock))

    @router.get("/children/{child_id}/grant-context")
    def context(
        child_id: UUID,
        request: Request,
        response: Response,
        subject_type: Annotated[SubjectType, Query(alias="subjectType")],
        subject_id: Annotated[UUID, Query(alias="subjectId")],
        org_id: Annotated[UUID | None, Query(alias="orgId")] = None,
    ) -> ApiReply[GrantContext]:
        session = access.session(request)
        data = service.context(session, str(child_id), subject_type, str(subject_id), str(org_id) if org_id else None)
        return ApiReply(data=data, meta=response_meta(response, access.clock))

    @router.get("/children/{child_id}/grants")
    def grants(
        child_id: UUID,
        request: Request,
        response: Response,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[GrantView, ...]]:
        page = service.list(access.session(request), str(child_id), limit=limit, cursor=cursor)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.grants, meta=meta)

    @router.get("/children/{child_id}/grants/{subject_id}")
    def grant(
        child_id: UUID,
        subject_id: UUID,
        request: Request,
        response: Response,
        subject_type: Annotated[SubjectType, Query(alias="subjectType")],
    ) -> ApiReply[GrantView]:
        data = service.get(access.session(request), str(child_id), subject_type, str(subject_id))
        return ApiReply(data=data, meta=response_meta(response, access.clock, revision=data.revision))

    @router.put("/children/{child_id}/grants/{subject_id}")
    def save_grant(
        child_id: UUID,
        subject_id: UUID,
        body: SaveGrant,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[GrantView]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        result = service.save(session, str(child_id), str(subject_id), body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision = result.operation_id, result.result.revision
        meta.server_time = access.clock()
        return ApiReply(data=result.result, meta=meta)

    @router.get("/children/{child_id}/grant-operations/{operation_id}")
    def grant_operation(
        child_id: UUID,
        operation_id: UUID,
        request: Request,
        response: Response,
        subject_type: Annotated[SubjectType, Query(alias="subjectType")],
        subject_id: Annotated[UUID, Query(alias="subjectId")],
    ) -> ApiReply[GrantOperation]:
        data = service.operation(
            access.session(request), str(child_id), str(operation_id), subject_type, str(subject_id)
        )
        return ApiReply(data=data, meta=response_meta(response, access.clock))
