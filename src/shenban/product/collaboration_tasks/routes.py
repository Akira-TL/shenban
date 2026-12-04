from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.collaboration_tasks.models import (
    Assignee,
    Change,
    ChildChoice,
    Collaboration,
    CollaborationContext,
    CollaborationUpdate,
    CreateCollaboration,
    Listing,
    TaskStatus,
    UpdateCollaboration,
)
from shenban.product.collaboration_tasks.service import CollaborationTasks, field_error
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta

OrganizationHeader = Annotated[UUID | None, Header(alias="X-Organization-ID")]
Organization = Annotated[UUID | None, Query(alias="orgId")]
Group = Annotated[UUID | None, Query(alias="groupId")]
Child = Annotated[UUID | None, Query(alias="childId")]
Owner = Annotated[UUID | None, Query(alias="ownerId")]
Limit = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[str | None, Query(max_length=4096)]
Search = Annotated[str, Query(max_length=100)]


def selected_org(request: Request, query: UUID | None, header: UUID | None) -> UUID | None:
    for name in ("orgId", "groupId", "childId", "ownerId", "status", "q", "cursor", "limit", "beforeRevision"):
        if len(request.query_params.getlist(name)) > 1:
            raise field_error(name, "同一查询字段只能提供一次。")
    header_scope = organization_selection(request, header)
    if query is not None and header_scope is not None and str(query) != header_scope:
        raise field_error("orgId", "请求中的机构范围不一致。")
    return query if query is not None else header


def operation_key(request: Request, value: UUID) -> UUID:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise field_error("Idempotency-Key", "请提供唯一的事项操作编号。")
    return value


def mount_collaboration_tasks(router: APIRouter, access: ProductAccess) -> None:
    service = CollaborationTasks(access)
    tasks = APIRouter(prefix="/collaborations")

    @tasks.get("/context")
    def context(
        request: Request,
        response: Response,
        org_id: Organization = None,
        group_id: Group = None,
        child_id: Child = None,
        organization: OrganizationHeader = None,
    ) -> ApiReply[CollaborationContext]:
        selected = selected_org(request, org_id, organization)
        value = service.context(access.session(request), selected, group_id, child_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @tasks.get("/children")
    def children(
        request: Request,
        response: Response,
        org_id: Organization = None,
        group_id: Group = None,
        q: Search = "",
        limit: Limit = 20,
        cursor: Cursor = None,
        organization: OrganizationHeader = None,
    ) -> ApiReply[tuple[ChildChoice, ...]]:
        selected = selected_org(request, org_id, organization)
        page = service.children(access.session(request), selected, filters(group_id=group_id, query=q), limit, cursor)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.items, meta=meta)

    @tasks.get("/assignees")
    def assignees(
        request: Request,
        response: Response,
        child_id: Annotated[UUID, Query(alias="childId")],
        owner_id: Owner = None,
        org_id: Organization = None,
        group_id: Group = None,
        q: Search = "",
        limit: Limit = 20,
        cursor: Cursor = None,
        organization: OrganizationHeader = None,
    ) -> ApiReply[tuple[Assignee, ...]]:
        selected = selected_org(request, org_id, organization)
        listing = filters(child_id=child_id, group_id=group_id, query=q)
        page = service.assignees(access.session(request), selected, listing, limit, cursor, owner_id=owner_id)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.items, meta=meta)

    @tasks.get("")
    def index(
        request: Request,
        response: Response,
        org_id: Organization = None,
        child_id: Child = None,
        group_id: Group = None,
        status: TaskStatus | None = None,
        q: Search = "",
        limit: Limit = 20,
        cursor: Cursor = None,
        organization: OrganizationHeader = None,
    ) -> ApiReply[tuple[Collaboration, ...]]:
        selected = selected_org(request, org_id, organization)
        listing = filters(child_id=child_id, group_id=group_id, status=status, query=q)
        page = service.list(access.session(request), selected, listing, limit, cursor)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.items, meta=meta)

    @tasks.post("", status_code=201)
    def create(
        body: CreateCollaboration,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
        group_id: Group = None,
        org_id: Organization = None,
        organization: OrganizationHeader = None,
    ) -> ApiReply[Collaboration]:
        selected = selected_org(request, org_id, organization)
        if selected is not None and selected != body.org_id:
            raise field_error("orgId", "提交事项的机构与当前请求范围不一致。")
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        value = service.create(session, body, group_id, key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = value.revision, str(key), access.clock()
        return ApiReply(data=value, meta=meta)

    @tasks.get("/operations/{operation_id}")
    def operation(
        operation_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
        group_id: Group = None,
        organization: OrganizationHeader = None,
    ) -> ApiReply[CollaborationUpdate]:
        selected = selected_org(request, org_id, organization)
        value = service.operation(access.session(request), selected, group_id, operation_id)
        meta = response_meta(response, access.clock, revision=value.collaboration.revision)
        meta.operation_id = str(operation_id)
        return ApiReply(data=value, meta=meta)

    @tasks.get("/{collaboration_id}")
    def detail(
        collaboration_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
        group_id: Group = None,
        organization: OrganizationHeader = None,
    ) -> ApiReply[Collaboration]:
        selected = selected_org(request, org_id, organization)
        value = service.detail(access.session(request), selected, group_id, collaboration_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @tasks.get("/{collaboration_id}/history")
    def history(
        collaboration_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
        group_id: Group = None,
        organization: OrganizationHeader = None,
        limit: Limit = 20,
        before_revision: Annotated[int | None, Query(alias="beforeRevision", ge=1)] = None,
    ) -> ApiReply[tuple[Change, ...]]:
        selected = selected_org(request, org_id, organization)
        page = service.history(access.session(request), selected, group_id, collaboration_id, limit, before_revision)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.items, meta=meta)

    @tasks.patch("/{collaboration_id}")
    def update(
        collaboration_id: UUID,
        body: UpdateCollaboration,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
        org_id: Organization = None,
        group_id: Group = None,
        organization: OrganizationHeader = None,
    ) -> ApiReply[CollaborationUpdate]:
        selected = selected_org(request, org_id, organization)
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        value = service.update(session, selected, group_id, collaboration_id, body, key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = value.collaboration.revision, str(key), access.clock()
        return ApiReply(data=value, meta=meta)

    router.include_router(tasks)


def filters(
    *,
    child_id: UUID | None = None,
    group_id: UUID | None = None,
    status: TaskStatus | None = None,
    query: str = "",
) -> Listing:
    try:
        return Listing(child_id=child_id, group_id=group_id, status=status, query=query)
    except ValueError:
        raise field_error("q", "搜索词格式无效，请使用单行文本。") from None
