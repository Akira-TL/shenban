from fastapi import FastAPI, Request
from starlette.datastructures import Headers
from starlette.responses import HTMLResponse
from starlette.types import Message, Receive, Scope, Send

from shenban.api.page import render_page
from shenban.product.errors import ProductError, handle_product_error


class ShenbanFastAPI(FastAPI):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await super().__call__(scope, receive, send)
            return
        product = scope["path"].startswith("/api/v1/")
        demo = scope["path"].startswith("/demo/")
        if not product and not demo:
            await super().__call__(scope, receive, send)
            return
        replaced = False

        async def display_error(message: Message) -> None:
            nonlocal replaced
            if replaced:
                return
            if message["type"] == "http.response.start":
                status = message["status"]
                if product and status == 413:
                    replaced = True
                    error = ProductError(413, "PAYLOAD_TOO_LARGE", "请求内容超过允许大小，请缩小文件后重新提交")
                    response = await handle_product_error(Request(scope, receive), error)
                    await response(scope, receive, send)
                    return
                content_type = Headers(raw=message["headers"]).get("content-type", "")
                if demo and status in (400, 413, 422) and "text/html" not in content_type:
                    replaced = True
                    text = "录音或识别版本未填写正确，请重新选择后提交。"
                    if status == 413:
                        text = "录音文件过大，请选择不超过30秒的短录音。"
                    await HTMLResponse(render_page(error=text), status_code=status)(scope, receive, send)
                    return
            await send(message)

        await super().__call__(scope, receive, display_error)
