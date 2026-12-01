import secrets
from collections.abc import Callable
from dataclasses import replace

from fastapi import Request

from shenban.product.child_workspace.access import restricted_session, retire_replaced_child_session
from shenban.product.child_workspace.schema import initialize as initialize_child_sessions
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import IdentityStore, csrf_token


class ProductAccess:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.identities = IdentityStore(settings)
        initialize_child_sessions(settings)
        self.guardian_ids: Callable[[str], tuple[str, ...]] | None = None

    def project(self, session: ActiveSession) -> ActiveSession:
        restricted = restricted_session(self.settings, self.identities, session, self.clock)
        if restricted is not None:
            return restricted
        if self.guardian_ids is None:
            return session
        identity = session.identity.model_copy(
            update={"guardian_child_ids": self.guardian_ids(session.identity.user_id)}
        )
        return replace(session, identity=identity)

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

    def _authenticate(self, request: Request) -> ActiveSession:
        self.transport(request)
        return self.identities.authenticate(request.cookies.get(self.settings.cookie_name), self.clock())

    def session(self, request: Request) -> ActiveSession:
        return self.project(self._authenticate(request))

    def _authenticated_write(self, request: Request) -> ActiveSession:
        self.origin(request)
        session = self._authenticate(request)
        if not secrets.compare_digest(request.headers.get("x-csrf-token", ""), csrf_token(session.token)):
            raise ProductError(403, "GRANT_DENIED", "会话验证未通过，请刷新当前页面后重试")
        return session

    def write(self, request: Request) -> ActiveSession:
        return self.project(self._authenticated_write(request))

    def login(self, request: Request, credential: str) -> ActiveSession:
        self.origin(request)
        self.transport(request)
        self.identities.check_exchange_limit(request.client.host if request.client else "unknown", self.clock())
        session = self.identities.exchange(credential, self.clock())
        try:
            result = self.project(session)
            old_token = request.cookies.get(self.settings.cookie_name)
            if old_token:
                retire_replaced_child_session(self.settings, old_token, self.clock())
            return result
        except ProductError:
            self.identities.revoke(session, self.clock())
            raise

    def logout(self, request: Request, session_id: str) -> None:
        session = self._authenticated_write(request)
        if session_id != session.session_id:
            raise ProductError(403, "GRANT_DENIED", "会话验证未通过，请刷新当前页面后重试")
        self.identities.revoke(session, self.clock())
