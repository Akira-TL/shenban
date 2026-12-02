from collections.abc import Callable
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import StrictBool, field_validator

from shenban.product.child_workspace.service import ChildWorkspace, WorkspaceSession
from shenban.product.errors import ApiModel, ProductError
from shenban.product.grants.models import DataOrigin
from shenban.product.identity.models import ActiveSession, SessionMeta
from shenban.product.identity.store import csrf_token, expired

if TYPE_CHECKING:
    from shenban.product.access import ProductAccess


class ActivateChild(ApiModel):
    child_id: UUID
    confirmed: StrictBool

    @field_validator("confirmed")
    @classmethod
    def explicitly_confirmed(cls, value: bool) -> bool:
        if not value:
            raise ValueError("须由主监护人明确确认")
        return value


Capability = Literal["expression.text", "expression.phrase", "expression.audio", "reading"]
BASE_CAPABILITIES: tuple[Capability, ...] = ("expression.text", "expression.phrase", "reading")


class ChildWorkspaceView(ApiModel):
    child_id: str
    nickname: str
    timezone: str
    capabilities: tuple[Capability, ...] = BASE_CAPABILITIES
    data_origin: DataOrigin


class ChildWorkspaceReply(ApiModel):
    data: ChildWorkspaceView | None
    meta: SessionMeta


def mount_child_workspace(
    router: APIRouter, access: "ProductAccess", capture_allowed: Callable[[ActiveSession, str], bool]
) -> None:
    workspace = ChildWorkspace(access.settings, access.identities, access.clock)

    def reply(result: WorkspaceSession, response: Response) -> ChildWorkspaceReply:
        session, authority = result.session, result.authority
        expires_at = session.expires_at
        view = None
        if authority is not None:
            if authority.expires_at is not None:
                expires_at = min(expires_at, authority.expires_at)
            child_id = authority.activity.child_id
            capabilities = BASE_CAPABILITIES
            if capture_allowed(session, child_id):
                capabilities = (*capabilities, "expression.audio")
            view = ChildWorkspaceView(
                child_id=child_id,
                nickname=authority.nickname,
                timezone=authority.activity.timezone,
                data_origin=authority.activity.data_origin,
                capabilities=capabilities,
            )
        now = access.clock()
        if expires_at <= now:
            raise expired()
        request_id = str(uuid4())
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Request-ID"] = request_id
        if result.replaced:
            response.set_cookie(
                access.settings.cookie_name,
                session.token,
                max_age=max(0, int((expires_at - now).total_seconds())),
                secure=access.settings.secure_cookie,
                httponly=True,
                samesite="strict",
                path="/",
            )
        return ChildWorkspaceReply(
            data=view,
            meta=SessionMeta(
                request_id=request_id,
                server_time=now,
                session_id=session.session_id,
                session_expires_at=expires_at,
                csrf_token=csrf_token(session.token),
            ),
        )

    def check_query(request: Request) -> None:
        if request.query_params:
            raise ProductError(422, "VALIDATION_FAILED", "儿童会话不接受查询参数")

    @router.get("/session/child")
    def current(request: Request, response: Response) -> ChildWorkspaceReply:
        session = access.session(request)
        check_query(request)
        return reply(workspace.current(session), response)

    @router.post("/session/child")
    def activate(body: ActivateChild, request: Request, response: Response) -> ChildWorkspaceReply:
        session = access.write(request)
        check_query(request)
        return reply(workspace.activate(session, str(body.child_id)), response)
