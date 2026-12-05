from collections.abc import Callable
from http.client import HTTPException, HTTPMessage, HTTPResponse
from re import fullmatch
from ssl import SSLContext
from typing import IO, cast
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

from shenban.product.errors import ApiModel, ProductError

_MAX_RESPONSE_BYTES = 1024 * 1024


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> None:
        return None


class GatewayTransport:
    def __init__(
        self,
        root: str | None,
        token: str | None,
        *,
        failure: Callable[[], ProductError],
        denied: Callable[[], ProductError],
        tls_context: SSLContext | None = None,
    ) -> None:
        self._root = root
        self._token = token
        self._failure = failure
        self._denied = denied
        self._private_opener = (
            build_opener(_RejectRedirects(), ProxyHandler({}), HTTPSHandler(context=tls_context))
            if tls_context is not None
            else None
        )

    def post[Model: ApiModel](
        self,
        operation: str,
        query: ApiModel,
        model: type[Model],
        *,
        verify: bool = False,
        timeout: float = 10,
    ) -> Model:
        try:
            url = self._endpoint(operation)
            token = self._token
            if not token or not token.isascii() or not token.isprintable() or any(part.isspace() for part in token):
                raise self._failure()
            request = Request(
                url,
                data=query.model_dump_json(by_alias=True).encode("utf-8"),
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {token}",
                },
                method="POST",
            )
            opener = self._private_opener or build_opener(_RejectRedirects())
            with cast(HTTPResponse, opener.open(request, timeout=timeout)) as response:
                if verify and response.status in (401, 403):
                    raise self._denied()
                if not 200 <= response.status < 300:
                    raise self._failure()
                payload = self._read(response)
            return model.model_validate_json(payload, strict=True)
        except HTTPError as error:
            denied = verify and error.code in (401, 403)
            try:
                error.close()
            except OSError:
                pass
            if denied:
                raise self._denied() from None
            raise self._failure() from None
        except (HTTPException, OSError, ValueError):
            raise self._failure() from None

    def _endpoint(self, operation: str) -> str:
        if fullmatch(r"[a-z]+(?:/[a-z]+)*", operation) is None:
            raise self._failure()
        root = self._root
        if not root or any(part.isspace() or not part.isprintable() for part in root):
            raise self._failure()
        parsed = urlsplit(root)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or "?" in root
            or "#" in root
        ):
            raise self._failure()
        _ = parsed.port
        return f"{root.rstrip('/')}/{operation}"

    def _read(self, response: HTTPResponse) -> bytes:
        content_type = response.headers.get_content_type()
        if content_type != "application/json" and not (
            content_type.startswith("application/") and content_type.endswith("+json")
        ):
            raise self._failure()
        encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
        if encoding != "identity":
            raise self._failure()
        lengths = response.headers.get_all("Content-Length", [])
        if len(lengths) > 1:
            raise self._failure()
        declared_length: int | None = None
        if lengths:
            value = lengths[0].strip()
            if not value.isascii() or not value.isdecimal():
                raise self._failure()
            declared_length = int(value)
            if declared_length > _MAX_RESPONSE_BYTES:
                raise self._failure()
        payload = response.read(_MAX_RESPONSE_BYTES)
        if declared_length is not None and len(payload) != declared_length:
            raise self._failure()
        if len(payload) == _MAX_RESPONSE_BYTES and not response.isclosed():
            raise self._failure()
        return payload
