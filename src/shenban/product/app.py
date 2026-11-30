import secrets
from uuid import uuid4

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError

from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ErrorResponse, ProductError, handle_product_error, handle_product_validation
from shenban.product.identity.models import ActiveSession, IdentityResponse, LoginRequest, LogoutRequest, SessionMeta
from shenban.product.identity.store import IdentityStore, csrf_token


def mount_product(app: FastAPI, settings: ProductSettings, clock: Clock = utc_now) -> None:
    router = APIRouter(
        prefix="/api/v1",
        responses={
            401: {"model": ErrorResponse, "description": "身份凭证或会话不可用"},
            403: {"model": ErrorResponse, "description": "请求来源或会话验证失败"},
            422: {"model": ErrorResponse, "description": "字段无效，不回显秘密"},
            429: {"model": ErrorResponse, "description": "请求过多，按Retry-After重试"},
            503: {"model": ErrorResponse, "description": "当前传输或接入配置不可用"},
        },
    )
    store = IdentityStore(settings)

    def transport(request: Request) -> None:
        if settings.secure_cookie and request.url.scheme != "https":
            raise ProductError(503, "SERVICE_UNAVAILABLE", "请使用安全连接进行身份验证")
        if not settings.secure_cookie and request.url.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "当前身份配置仅允许本机安全接入")

    def same_origin(request: Request) -> None:
        origin = request.headers.get("origin")
        if origin is not None and origin != str(request.base_url).rstrip("/"):
            raise ProductError(403, "GRANT_DENIED", "请从声伴当前页面重新操作")
        if request.headers.get("sec-fetch-site") == "cross-site":
            raise ProductError(403, "GRANT_DENIED", "不允许跨站点发起此操作")

    def result(session: ActiveSession, response: Response) -> IdentityResponse:
        request_id = str(uuid4())
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Request-ID"] = request_id
        return IdentityResponse(
            data=session.identity,
            meta=SessionMeta(
                request_id=request_id,
                server_time=clock(),
                session_id=session.session_id,
                session_expires_at=session.expires_at,
                csrf_token=csrf_token(session.token),
            ),
        )

    @router.get("/me")
    def me(request: Request, response: Response) -> IdentityResponse:
        transport(request)
        session = store.authenticate(request.cookies.get(settings.cookie_name), clock())
        return result(session, response)

    @router.post("/session/login")
    def login(body: LoginRequest, request: Request, response: Response) -> IdentityResponse:
        same_origin(request)
        transport(request)
        store.check_exchange_limit(request.client.host if request.client else "unknown", clock())
        session = store.exchange(body.credential, clock())
        response.set_cookie(
            settings.cookie_name,
            session.token,
            max_age=settings.session_ttl_seconds,
            secure=settings.secure_cookie,
            httponly=True,
            samesite="strict",
        )
        return result(session, response)

    @router.post("/session/logout", status_code=204)
    def logout(body: LogoutRequest, request: Request) -> Response:
        same_origin(request)
        transport(request)
        session = store.authenticate(request.cookies.get(settings.cookie_name), clock())
        if body.session_id != session.session_id or not secrets.compare_digest(
            request.headers.get("x-csrf-token", ""), csrf_token(session.token)
        ):
            raise ProductError(403, "GRANT_DENIED", "会话验证未通过，请刷新当前页面后重试")
        store.revoke(session, clock())
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        response.delete_cookie(settings.cookie_name, secure=settings.secure_cookie, httponly=True, samesite="strict")
        return response

    app.add_exception_handler(ProductError, handle_product_error)
    app.add_exception_handler(RequestValidationError, handle_product_validation)
    app.include_router(router)
