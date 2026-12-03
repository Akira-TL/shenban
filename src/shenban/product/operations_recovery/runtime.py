import os
import socket
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

import uvicorn
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from shenban.api.app import create_app
from shenban.api.backend import WhisperRecognizer
from shenban.api.service import SpeechService
from shenban.product.operations_recovery.config import (
    Configuration,
    OperationsError,
    actual_path,
    private_directory,
    private_file,
)
from shenban.product.operations_recovery.ledger import check_store, lineage_lease, read_position
from shenban.product.recovery.lease import store_lease


class ApprovedApplication:
    def __init__(self, app: ASGIApp, pages: tuple[str, ...]) -> None:
        self.app = app
        self.pages = frozenset(pages)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind == "lifespan":
            await self.app(scope, receive, send)
            return
        path = cast(str, scope.get("path", ""))
        product_api = path.startswith("/api/v1/")
        if kind == "http" and (product_api or path in self.pages or path == "/health" or path.startswith("/assets/")):
            await self.app(scope, receive, send)
        elif kind == "http":
            await PlainTextResponse("没有可访问的产品路由", status_code=404)(scope, receive, send)
        elif kind == "websocket":
            if product_api:
                await self.app(scope, receive, send)
            else:
                await send({"type": "websocket.close", "code": 1008})


class ManagedServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, ready: Callable[[], None]) -> None:
        super().__init__(config)
        self.notify_ready = ready

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            self.notify_ready()


def serve(config: Configuration, ready: Callable[[], None]) -> None:
    config.require_approved()
    locations = config.locations
    if actual_path(locations.project_root) != Path.cwd():
        raise OperationsError("运行目录与批准的发布目录不一致")
    frontend = actual_path(locations.frontend_dist)
    if not frontend.is_dir() or not (frontend / "assets").is_dir():
        raise OperationsError("批准的前端构建目录或静态资源缺失")
    if not (locations.project_root / "uv.lock").is_file():
        raise OperationsError("批准的发布目录缺少依赖锁文件")
    cache = actual_path(locations.model_cache_directory)
    if not cache.is_dir():
        raise OperationsError("批准的模型缓存目录缺失")
    cert, key = actual_path(locations.tls_certificate), private_file(locations.tls_key)
    if not cert.is_file():
        raise OperationsError("缺少部署配置指定的 TLS 证书")
    os.environ.update({"HF_HOME": str(cache), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
    scratch = private_directory(locations.scratch_directory)
    product = config.product()
    with lineage_lease(config), TemporaryDirectory(dir=scratch, prefix=".service-") as work:
        os.environ.update({"TMPDIR": work, "MPLCONFIGDIR": work, "CUDA_CACHE_PATH": work})
        with store_lease(product, offline=True):
            if check_store(product, recovered=True) != read_position(config):
                raise OperationsError("资料库与权威删除清单尚未同步")
            app = create_app(
                SpeechService(WhisperRecognizer(), Path(work)),
                mode="product",
                frontend_dist=frontend,
                product_settings=product,
            )
            routes = {getattr(route, "path", None) for route in app.routes}
            if set(config.service.web_paths) - routes:
                raise OperationsError("批准的开放页面与当前发布路由不一致")
            if check_store(product, recovered=True) != read_position(config):
                raise OperationsError("应用加载后删除清单尚未达到当前序号")
        server = ManagedServer(
            uvicorn.Config(
                ApprovedApplication(app, config.service.web_paths),
                host="127.0.0.1",
                port=config.service.port,
                workers=1,
                ssl_certfile=str(cert),
                ssl_keyfile=str(key),
                proxy_headers=False,
                access_log=False,
                server_header=False,
                limit_concurrency=config.service.connection_limit,
                timeout_graceful_shutdown=config.service.graceful_shutdown_seconds,
            ),
            ready,
        )
        server.run()
        if not server.started:
            raise OperationsError("服务未完成应用启动和 HTTPS 监听")
