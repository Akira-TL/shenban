from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.children.models import (
    ChildView,
    ConsentView,
    CreateChildRequest,
    OnboardingContext,
    OnboardingOperation,
    PrepareConsentRequest,
    PreparedConsentView,
)
from shenban.product.children.mutations.models import ArchiveChild, ChildOperation, ProfilePatch
from shenban.product.children.mutations.service import ChildMutations
from shenban.product.children.onboarding.policy import OnboardingAuthority
from shenban.product.children.onboarding.service import RegistrationService
from shenban.product.children.paging import ChildPage
from shenban.product.children.staff import StaffChildDirectory, StaffChildPage, StaffChildView
from shenban.product.children.store import ChildStore
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta


def mount_children(router: APIRouter, access: ProductAccess) -> None:
    store = ChildStore(access.settings, access.clock)
    directory = StaffChildDirectory(access)
    authority = OnboardingAuthority(access.settings, access.clock)
    registration = RegistrationService(access.settings, access.clock)
    mutations = ChildMutations(access.settings, access.clock)
    access.guardian_ids = store.guardian_ids

    def guardian(request: Request, *, write: bool = False) -> ActiveSession:
        session = access.write(request) if write else access.session(request)
        if Role.GUARDIAN not in session.identity.roles:
            raise ProductError(403, "GRANT_DENIED", "当前身份没有可用的监护管理权限")
        return session

    @router.get("/children")
    def children(
        request: Request,
        response: Response,
        q: Annotated[str, Query(max_length=100)] = "",
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
        x_organization_id: Annotated[UUID | None, Header()] = None,
        group_id: Annotated[UUID | None, Query(alias="groupId")] = None,
    ) -> ApiReply[tuple[ChildView, ...] | tuple[StaffChildView, ...]]:
        org_id = organization_selection(request, x_organization_id)
        if len(request.query_params.getlist("groupId")) > 1 or (group_id is not None and org_id is None):
            raise ProductError(422, "VALIDATION_FAILED", "班组筛选须指定唯一班组和机构。")
        page: ChildPage | StaffChildPage
        if org_id is None:
            session = guardian(request)
            page = store.list(session.identity.user_id, query=q, limit=limit, cursor=cursor)
        else:
            page = directory.list(
                access.session(request), org_id, query=q, limit=limit, cursor=cursor, group_id=group_id
            )
        meta = response_meta(response, access.clock)
        meta.next_cursor = page.next_cursor
        meta.has_more = page.next_cursor is not None
        return ApiReply(data=page.children, meta=meta)

    @router.get("/onboarding/context")
    def context(request: Request, response: Response) -> ApiReply[OnboardingContext]:
        session = guardian(request)
        return ApiReply(
            data=authority.context(session.identity),
            meta=response_meta(response, access.clock),
        )

    @router.post("/onboarding/consents", status_code=201)
    def prepare(
        body: PrepareConsentRequest,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[PreparedConsentView]:
        session = guardian(request, write=True)
        return ApiReply(
            data=registration.prepare(session, body, idempotency_key),
            meta=response_meta(response, access.clock),
        )

    @router.get("/onboarding/operations/{operation_id}")
    def operation(operation_id: UUID, request: Request, response: Response) -> ApiReply[OnboardingOperation]:
        session = guardian(request)
        return ApiReply(
            data=registration.operation(session.identity.user_id, str(operation_id)),
            meta=response_meta(response, access.clock),
        )

    @router.post("/children", status_code=201)
    def create_child(
        body: CreateChildRequest,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[ChildView]:
        session = guardian(request, write=True)
        meta = response_meta(response, access.clock)
        child = registration.create(session, body, idempotency_key, meta.request_id)
        meta.revision = child.revision
        meta.server_time = access.clock()
        return ApiReply(data=child, meta=meta)

    @router.get("/children/{child_id}")
    def child(
        child_id: UUID,
        request: Request,
        response: Response,
        x_organization_id: Annotated[UUID | None, Header()] = None,
        group_id: Annotated[UUID | None, Query(alias="groupId")] = None,
    ) -> ApiReply[ChildView | StaffChildView]:
        org_id = organization_selection(request, x_organization_id)
        if len(request.query_params.getlist("groupId")) > 1 or (group_id is not None and org_id is None):
            raise ProductError(422, "VALIDATION_FAILED", "班组筛选须指定唯一班组和机构。")
        value: ChildView | StaffChildView
        if org_id is None:
            session = guardian(request)
            value = store.get(session.identity.user_id, str(child_id))
        else:
            value = directory.get(access.session(request), org_id, str(child_id), group_id=group_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @router.patch("/children/{child_id}")
    def update_child(
        child_id: UUID,
        body: ProfilePatch,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[ChildView]:
        session = guardian(request, write=True)
        meta = response_meta(response, access.clock)
        operation = mutations.update(session, str(child_id), body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id = operation.result.revision, operation.operation_id
        meta.server_time = access.clock()
        return ApiReply(data=operation.result, meta=meta)

    @router.get("/child-operations/{operation_id}")
    def child_operation(operation_id: UUID, request: Request, response: Response) -> ApiReply[ChildOperation]:
        session = guardian(request)
        return ApiReply(
            data=mutations.operation(session, str(operation_id)), meta=response_meta(response, access.clock)
        )

    @router.get("/children/{child_id}/consents")
    def consents(
        child_id: UUID,
        request: Request,
        response: Response,
        include_history: Annotated[bool, Query(alias="includeHistory")] = False,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[ConsentView, ...]]:
        session = guardian(request)
        page = store.consents(
            session.identity.user_id,
            str(child_id),
            include_history=include_history,
            limit=limit,
            cursor=cursor,
        )
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.consents, meta=meta)

    @router.post("/children/{child_id}/archive")
    def archive_child(
        child_id: UUID,
        body: ArchiveChild,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[ChildView]:
        session = guardian(request, write=True)
        meta = response_meta(response, access.clock)
        operation = mutations.archive(session, str(child_id), body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id = operation.result.revision, operation.operation_id
        return ApiReply(data=operation.result, meta=meta)
