from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import bound_authority
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource
from shenban.product.identity.models import Role
from shenban.product.notifications import collaboration_inbox
from shenban.product.notifications.dead_letters import dead_letters, operator, queue_replay, read_replay
from shenban.product.notifications.inbox import acknowledge as acknowledge_inbox
from shenban.product.notifications.inbox import inbox_checkpoint, mark_read, notification_target, page
from shenban.product.notifications.models import (
    AcknowledgeNotifications,
    ClientReceipt,
    CollaborationNotificationPage,
    DeadLetter,
    DeliveryReceipt,
    InboxCheckpoint,
    MarkRead,
    MarkReadResult,
    Notification,
    NotificationMeta,
    NotificationPage,
    ReplayDelivery,
    ReplayReceipt,
    ReplayStatus,
    StaffNotice,
)
from shenban.product.notifications.schema import RELIABLE_DELIVERY_SCHEMA, SCHEMA
from shenban.product.notifications.store import delivery, receipt, request_transaction, require_effective_delivery
from shenban.product.notifications.worker import maintain
from shenban.product.organizations.access import organization_selection
from shenban.product.plans.permissions import PlanPermissions
from shenban.product.responses import ApiReply, response_meta

Organization = Annotated[UUID | None, Header(alias="X-Organization-ID")]
NoticeCursor = Annotated[str | None, Query(min_length=1, max_length=1024)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
Unread = Annotated[bool, Query(alias="unreadOnly")]


def staff_organization(request: Request, org_id: UUID | None) -> str:
    selected = organization_selection(request, org_id)
    if selected is None:
        raise ProductError(422, "VALIDATION_FAILED", "请选择收件事项所在的机构")
    return selected


def unique_query(request: Request, *fields: str) -> None:
    if any(len(request.query_params.getlist(field)) > 1 for field in fields):
        raise ProductError(422, "VALIDATION_FAILED", "同一查询字段只能提供一次")


def mount_notifications(router: APIRouter, access: ProductAccess) -> None:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)
        conn.executescript(RELIABLE_DELIVERY_SCHEMA)
    permissions = PlanPermissions(access)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(target=maintain, args=(access, stop), name="product-notification-delivery", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            await run_in_threadpool(worker.join)

    routes = APIRouter(lifespan=lifespan)

    @routes.get("/plan-deliveries/{delivery_id}")
    def get_receipt(
        delivery_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[DeliveryReceipt]:
        session = access.session(request)
        selected = organization_selection(request, org_id)
        with request_transaction(access.settings) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            row = delivery(conn, delivery_id)
            resource = ChildResource(row["plan_version_id"], row["child_id"], row["data_origin"], True)
            if Role.CHILD in identity.roles:
                if selected is not None:
                    raise permissions.grants.denied()
                activity = bound_authority(
                    conn, access.settings, access.identities, session, identity, row["child_id"], now
                )
                require_effective_delivery(conn, row, activity.activity.timezone, now)
            elif selected is None:
                permissions.grants.for_identity(conn, identity, resource, "plan.read", "service", None)
            else:
                if not any(m.org_id == selected and m.role == Role.THERAPIST for m in identity.memberships):
                    raise permissions.grants.denied()
                permissions.organization(conn, identity, resource, selected, write=False)
            data = receipt(row)
        return ApiReply(data=data, meta=response_meta(response, access.clock))

    @routes.post("/plan-deliveries/{delivery_id}/acknowledge")
    def acknowledge(
        delivery_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[DeliveryReceipt]:
        session = access.write(request)
        if session.identity.roles != (Role.CHILD,) or organization_selection(request, org_id) is not None:
            raise permissions.grants.denied()
        with request_transaction(access.settings, write=True) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            row = delivery(conn, delivery_id)
            activity = bound_authority(
                conn, access.settings, access.identities, session, identity, row["child_id"], now
            )
            require_effective_delivery(conn, row, activity.activity.timezone, now)
            if row["state"] == "delivered":
                changed = conn.execute(
                    "UPDATE product_plan_deliveries SET state='acknowledged',acknowledged_at=?,acknowledged_by=? "
                    "WHERE delivery_id=? AND state='delivered' RETURNING *",
                    (now.timestamp(), identity.user_id, str(delivery_id)),
                ).fetchone()
                if changed is None:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "计划投递状态已变化，请刷新后重试")
                row = changed
            data = receipt(row)
        return ApiReply(data=data, meta=response_meta(response, access.clock))

    @routes.get("/notifications")
    def get_notifications(
        request: Request,
        response: Response,
        cursor: NoticeCursor = None,
        unread_only: Unread = False,
        limit: PageLimit = 20,
        org_id: Organization = None,
    ) -> NotificationPage | CollaborationNotificationPage:
        org = organization_selection(request, org_id)
        if org is not None:
            return staff_page(request, response, org, cursor, unread_only, limit)
        session = access.session(request)
        unique_query(request, "cursor", "unreadOnly", "limit")
        with request_transaction(access.settings) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            data, as_of, following = page(
                conn, access, identity, now, cursor=cursor, unread_only=unread_only, limit=limit
            )
            current = (
                inbox_checkpoint(conn, access, identity, session.session_id, now)
                if cursor is None and Role.GUARDIAN in identity.roles and Role.CHILD not in identity.roles
                else None
            )
        meta = response_meta(response, access.clock)
        return NotificationPage(
            data=data,
            meta=NotificationMeta(
                request_id=meta.request_id,
                server_time=max(meta.server_time, as_of),
                as_of=as_of,
                next_cursor=following,
                has_more=following is not None,
                checkpoint=current,
            ),
        )

    @routes.get("/notifications/checkpoint")
    def get_checkpoint(request: Request, response: Response) -> ApiReply[InboxCheckpoint]:
        session = access.session(request)
        with request_transaction(access.settings) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            if Role.GUARDIAN not in identity.roles or Role.CHILD in identity.roles:
                raise permissions.grants.denied()
            value = inbox_checkpoint(conn, access, identity, session.session_id, now)
        response.headers["Cache-Control"] = "no-store"
        return ApiReply(
            data=InboxCheckpoint(session_id=UUID(session.session_id), checkpoint=value),
            meta=response_meta(response, access.clock),
        )

    @routes.get("/notifications/{notification_id}/target")
    def guardian_target(
        notification_id: UUID,
        event_id: Annotated[UUID, Query(alias="eventId")],
        request: Request,
        response: Response,
    ) -> ApiReply[Notification]:
        unique_query(request, "eventId")
        session = access.session(request)
        with request_transaction(access.settings) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            if Role.GUARDIAN not in identity.roles or Role.CHILD in identity.roles:
                raise permissions.grants.denied()
            value = notification_target(conn, access, identity, now, notification_id, event_id)
        response.headers["Cache-Control"] = "no-store"
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    def update_read(body: MarkRead, request: Request, response: Response, org: str | None) -> ApiReply[MarkReadResult]:
        session = access.write(request)
        with request_transaction(access.settings, write=True) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            if org is None:
                count = mark_read(conn, access, identity, now, body)
            else:
                count = collaboration_inbox.mark_read(conn, access, identity, org, now, body)
        return ApiReply(data=MarkReadResult(updated_count=count), meta=response_meta(response, access.clock))

    @routes.patch("/notifications")
    def read_notifications(
        body: MarkRead, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[MarkReadResult]:
        return update_read(body, request, response, organization_selection(request, org_id))

    @routes.post("/notifications/acknowledge")
    def acknowledge_notifications(
        body: AcknowledgeNotifications,
        request: Request,
        response: Response,
    ) -> ApiReply[tuple[ClientReceipt, ...]]:
        session = access.write(request)
        with request_transaction(access.settings, write=True) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            if Role.GUARDIAN not in identity.roles or Role.CHILD in identity.roles:
                raise permissions.grants.denied()
            value = acknowledge_inbox(conn, access, identity, now, body)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    def staff_page(
        request: Request, response: Response, org: str, cursor: str | None, unread: bool, limit: int
    ) -> CollaborationNotificationPage:
        unique_query(request, "cursor", "unreadOnly", "limit")
        session = access.session(request)
        with request_transaction(access.settings) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            values, as_of, following = collaboration_inbox.page(
                conn,
                access,
                identity,
                org,
                now,
                cursor=cursor,
                unread=unread,
                limit=limit,
            )
            checkpoint = (
                collaboration_inbox.checkpoint(
                    conn,
                    access,
                    identity,
                    org,
                    session.session_id,
                    now,
                )
                if cursor is None
                else None
            )
        meta = response_meta(response, access.clock)
        return CollaborationNotificationPage(
            data=values,
            meta=NotificationMeta(
                request_id=meta.request_id,
                server_time=max(meta.server_time, as_of),
                as_of=as_of,
                next_cursor=following,
                has_more=following is not None,
                checkpoint=checkpoint,
            ),
        )

    @routes.get("/notifications/collaboration")
    def staff_notifications(
        request: Request,
        response: Response,
        org_id: Organization = None,
        cursor: NoticeCursor = None,
        unread: Unread = False,
        limit: PageLimit = 20,
    ) -> CollaborationNotificationPage:
        return staff_page(request, response, staff_organization(request, org_id), cursor, unread, limit)

    @routes.get("/notifications/collaboration/checkpoint")
    def staff_checkpoint(
        request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[InboxCheckpoint]:
        org = staff_organization(request, org_id)
        session = access.session(request)
        with request_transaction(access.settings) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            value = collaboration_inbox.checkpoint(conn, access, identity, org, session.session_id, now)
        return ApiReply(
            data=InboxCheckpoint(session_id=session.session_id, checkpoint=value),
            meta=response_meta(response, access.clock),
        )

    @routes.get("/notifications/collaboration/{notification_id}/target")
    def staff_target(
        notification_id: UUID,
        event_id: Annotated[UUID, Query(alias="eventId")],
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[StaffNotice]:
        org = staff_organization(request, org_id)
        unique_query(request, "eventId")
        session = access.session(request)
        with request_transaction(access.settings) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            value = collaboration_inbox.target(conn, access, identity, org, now, notification_id, event_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @routes.patch("/notifications/collaboration")
    def staff_mark_read(
        body: MarkRead,
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[MarkReadResult]:
        return update_read(body, request, response, staff_organization(request, org_id))

    @routes.post("/notifications/collaboration/acknowledge")
    def staff_acknowledge(
        body: AcknowledgeNotifications,
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[tuple[ClientReceipt, ...]]:
        org = staff_organization(request, org_id)
        session = access.write(request)
        with request_transaction(access.settings, write=True) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            value = collaboration_inbox.acknowledge(conn, access, identity, org, now, body)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @routes.get("/notifications/dead-letters")
    def inspect_dead_letters(
        request: Request,
        response: Response,
        org_id: Organization = None,
        cursor: NoticeCursor = None,
        limit: PageLimit = 20,
    ) -> ApiReply[tuple[DeadLetter, ...]]:
        org = organization_selection(request, org_id)
        unique_query(request, "cursor", "limit")
        session = access.session(request)
        with request_transaction(access.settings) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            values, following = dead_letters(conn, access, operator(conn, identity, org, now), now, cursor, limit)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = following, following is not None
        return ApiReply(data=values, meta=meta)

    @routes.post("/notifications/dead-letters/{event_id}/replay", status_code=202)
    def replay_dead_letter(
        event_id: UUID,
        body: ReplayDelivery,
        operation: Annotated[UUID, Header(alias="Idempotency-Key")],
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[ReplayReceipt]:
        if operation.int == 0 or request.headers.getlist("Idempotency-Key") != [str(operation)]:
            raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的重发操作编号")
        org = organization_selection(request, org_id)
        session = access.write(request)
        meta = response_meta(response, access.clock)
        with request_transaction(access.settings, write=True) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            value = queue_replay(
                conn,
                access,
                operator(conn, identity, org, now, replay=True),
                event_id,
                body,
                operation,
                meta.request_id,
                now,
            )
        meta.operation_id, meta.revision = str(operation), value.revision
        return ApiReply(data=value, meta=meta)

    @routes.get("/notifications/dead-letters/{event_id}/replays/{operation_id}")
    def inspect_replay(
        event_id: UUID,
        operation_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[ReplayStatus]:
        org = organization_selection(request, org_id)
        session = access.session(request)
        with request_transaction(access.settings) as conn:
            now = access.clock()
            identity = access.identities.current_identity(conn, session, now)
            value = read_replay(conn, access, operator(conn, identity, org, now), event_id, operation_id, now)
        meta = response_meta(response, access.clock, revision=value.revision)
        meta.operation_id = str(operation_id)
        return ApiReply(data=value, meta=meta)

    router.include_router(routes)
