from uuid import uuid4

from fastapi import Response
from pydantic import AwareDatetime

from shenban.product.database import Clock, utc_now
from shenban.product.errors import ApiModel


class ApiMeta(ApiModel):
    request_id: str
    server_time: AwareDatetime
    revision: int | None = None
    next_cursor: str | None = None
    has_more: bool = False
    operation_id: str | None = None


class ApiReply[T](ApiModel):
    data: T
    meta: ApiMeta


def response_meta(response: Response, clock: Clock = utc_now, *, revision: int | None = None) -> ApiMeta:
    request_id = str(uuid4())
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Request-ID"] = request_id
    return ApiMeta(request_id=request_id, server_time=clock(), revision=revision)
