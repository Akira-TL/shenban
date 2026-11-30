import secrets

from fastapi import Request

from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import IdentityStore, csrf_token


class ProductAccess:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.identities = IdentityStore(settings)

    def transport(self, request: Request) -> None:
        if self.settings.secure_cookie and request.url.scheme != "https":
            raise ProductError(503, "SERVICE_UNAVAILABLE", "请使用安全连接进行身份验证")
        if not self.settings.secure_cookie and request.url.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "当前身份配置仅允许本机安全接入")

    def origin(self, request: Request) -> None:
        origin = request.headers.get("origin")
        if origin is not None and origin != str(request.base_url).rstrip("/"):
            raise ProductError(403, "GRANT_DENIED", "请从声伴当前页面重新操作")
        if request.headers.get("sec-fetch-site") == "cross-site":
            raise ProductError(403, "GRANT_DENIED", "不允许跨站点发起此操作")

    def session(self, request: Request) -> ActiveSession:
        self.transport(request)
        return self.identities.authenticate(request.cookies.get(self.settings.cookie_name), self.clock())

    def write(self, request: Request) -> ActiveSession:
        self.origin(request)
        session = self.session(request)
        if not secrets.compare_digest(request.headers.get("x-csrf-token", ""), csrf_token(session.token)):
            raise ProductError(403, "GRANT_DENIED", "会话验证未通过，请刷新当前页面后重试")
        return session

    def login(self, request: Request, credential: str) -> ActiveSession:
        self.origin(request)
        self.transport(request)
        self.identities.check_exchange_limit(request.client.host if request.client else "unknown", self.clock())
        return self.identities.exchange(credential, self.clock())

    def logout(self, request: Request, session_id: str) -> None:
        session = self.write(request)
        if session_id != session.session_id:
            raise ProductError(403, "GRANT_DENIED", "会话验证未通过，请刷新当前页面后重试")
        self.identities.revoke(session, self.clock())
