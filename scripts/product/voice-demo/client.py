from contextlib import suppress
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx

from shenban.product.child_workspace.routes import ActivateChild, ChildWorkspaceReply
from shenban.product.database import ProductSettings, utc_now
from shenban.product.errors import ApiModel, ErrorResponse
from shenban.product.identity.models import IdentityResponse, LoginRequest, LogoutRequest, SessionMeta
from shenban.product.identity.store import IdentityStore
from shenban.product.responses import ApiReply


class VoiceClient:
    def __init__(self, port: int, settings: ProductSettings, origin: str | None) -> None:
        base_url = f"http://127.0.0.1:{port}"
        self.http = httpx.Client(base_url=base_url, trust_env=False, timeout=70)
        self.http.headers["Origin"] = origin or base_url
        if origin is not None:
            parsed = urlsplit(origin)
            if parsed.scheme != "https" or parsed.path or parsed.query or parsed.fragment or not parsed.hostname:
                raise ValueError("请输入站点登记的 HTTPS 来源")
            self.http.headers.update({"Host": parsed.netloc, "X-Forwarded-Proto": "https"})
        self.cookie = settings.cookie_name
        self.identities = IdentityStore(settings)
        self.session_id: str | None = None

    def request(self, method: str, path: str, expected: int, body: ApiModel | bytes | None = None) -> httpx.Response:
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("测试请求必须发送到本机产品接口")
        headers = {"Idempotency-Key": str(uuid4())} if method != "GET" else {}
        payload = body
        if isinstance(body, ApiModel):
            payload = body.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif isinstance(body, bytes):
            headers["Content-Type"] = "audio/wav"
        response = self.http.request(method, "/api/v1" + path, headers=headers, content=payload)
        if response.status_code != expected:
            code = ""
            with suppress(ValueError):
                code = ErrorResponse.model_validate_json(response.content).error.code
            raise RuntimeError(f"{method} {path} 返回 {response.status_code} {code}".strip())
        return response

    def reply[T](
        self, model: type[ApiReply[T]], method: str, path: str, expected: int = 200, body: ApiModel | None = None
    ) -> T:
        return model.model_validate_json(self.request(method, path, expected, body).content).data

    def update_session(self, response: httpx.Response, meta: SessionMeta) -> None:
        token = response.cookies.get(self.cookie)
        if not token:
            raise RuntimeError("站点没有签发联测会话")
        self.http.headers.update({"Cookie": f"{self.cookie}={token}", "X-CSRF-Token": meta.csrf_token})
        self.session_id = meta.session_id

    def issue(self, actor_id: UUID) -> str:
        return self.identities.issue(str(actor_id), utc_now()).credential

    def login(self, guardian: UUID) -> None:
        response = self.request("POST", "/session/login", 200, LoginRequest(credential=self.issue(guardian)))
        self.update_session(response, IdentityResponse.model_validate_json(response.content).meta)

    def activate(self, child: UUID) -> None:
        response = self.request("POST", "/session/child", 200, ActivateChild(child_id=child, confirmed=True))
        reply = ChildWorkspaceReply.model_validate_json(response.content)
        if reply.data is None or reply.data.child_id != str(child) or reply.data.data_origin != "synthetic":
            raise RuntimeError("测试会话未进入请求的合成儿童")
        self.update_session(response, reply.meta)

    def close(self) -> None:
        try:
            if self.session_id is not None:
                with suppress(httpx.HTTPError, RuntimeError):
                    self.request("POST", "/session/logout", 204, LogoutRequest(session_id=self.session_id))
        finally:
            self.http.close()
