import asyncio
import fcntl
import logging
import os
import signal
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from tests.product.family_demo.apps import gateway_app, product_app
from tests.product.family_demo.workspace import HOST, ROOT, Instance, read_private


class LocalServer(uvicorn.Server):
    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def server(app: FastAPI, port: int, *, certificate: Path | None = None, key: Path | None = None) -> LocalServer:
    return LocalServer(
        uvicorn.Config(
            app,
            host=HOST,
            port=port,
            ssl_certfile=certificate,
            ssl_keyfile=key,
            proxy_headers=False,
            access_log=False,
            log_config=None,
            server_header=False,
            ws="none",
            timeout_graceful_shutdown=5,
        )
    )


async def serve(instance: Instance, frontend: Path, logger: logging.Logger) -> None:
    private = instance.directory / "private"
    certificate, key = private / "gateway.crt", private / "gateway.key"
    for path in (certificate, key):
        read_private(path)
    os.environ.update(SSL_CERT_FILE=str(certificate), SSL_CERT_DIR=str(private), NO_PROXY=HOST, no_proxy=HOST)
    logging.getLogger("uvicorn.error").disabled = True
    http_port, tls_port = instance.manifest.http_port, instance.manifest.gateway_port
    http = server(product_app(instance, frontend), http_port)
    tls = server(gateway_app(instance, logger), tls_port, certificate=certificate, key=key)

    def finish() -> None:
        http.should_exit = tls.should_exit = True

    async def control(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            if await asyncio.wait_for(reader.readexactly(5), 2) == b"stop\n":
                finish()
                writer.write(b"ok\n")
                await writer.drain()
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    endpoint = instance.directory / "control.sock"
    if endpoint.is_socket():
        endpoint.unlink()
    with socket.create_server((HOST, http_port)) as http_socket, socket.create_server((HOST, tls_port)) as tls_socket:
        listener = await asyncio.start_unix_server(control, path=endpoint)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, finish)
        try:
            async with listener:
                logger.info("synthetic 本机服务启动 HTTP %d HTTPS %d", http_port, tls_port)
                print(f"合成家庭页面 http://{HOST}:{http_port}/account  网关 https://{HOST}:{tls_port}", flush=True)
                async with asyncio.TaskGroup() as group:
                    group.create_task(http.serve(sockets=[http_socket]))
                    group.create_task(tls.serve(sockets=[tls_socket]))
        finally:
            finish()
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.remove_signal_handler(sig)
            endpoint.unlink(missing_ok=True)
            logger.info("synthetic 本机服务停止")


def start(instance: Instance) -> None:
    directory = ROOT / "logs/family-demo"
    path = directory / f"{instance.directory.name}.log"
    if (
        path.resolve() != path
        or (instance.directory / "control.sock").is_symlink()
        or (instance.directory / "run.lock").is_symlink()
    ):
        raise ValueError("运行日志、实例锁和控制套接字须使用本实例的实际路径")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (instance.directory / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        logger = logging.getLogger("synthetic.family.demo")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        logger.addHandler(handler)
        try:
            with tempfile.TemporaryDirectory(prefix="web-", dir=instance.directory) as temp:
                frontend = ROOT / "frontend"
                subprocess.run(
                    [
                        str(frontend / "node_modules/.bin/vite"),
                        "build",
                        "--configLoader",
                        "native",
                        "--logLevel",
                        "error",
                        "--outDir",
                        temp,
                    ],
                    cwd=frontend,
                    check=True,
                    env={"PATH": os.environ["PATH"], "TMPDIR": str(instance.directory)},
                )
                asyncio.run(serve(instance, Path(temp), logger))
        finally:
            logger.removeHandler(handler)
            handler.close()


def stop(instance: Instance) -> None:
    endpoint = instance.directory / "control.sock"
    if endpoint.is_symlink() or (instance.directory / "run.lock").is_symlink():
        raise ValueError("实例锁和控制套接字须使用本实例的实际路径")
    deadline = time.monotonic() + 20
    requested = False
    with (instance.directory / "run.lock").open("a") as lock:
        while time.monotonic() < deadline:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                print("本实例已停止。")
                return
            if not requested:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(2)
                    try:
                        client.connect(str(endpoint))
                        client.sendall(b"stop\n")
                        with client.makefile("rb") as reply:
                            requested = reply.readline(4) == b"ok\n"
                    except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError):
                        pass
            time.sleep(0.1)
    raise TimeoutError("未能确认本实例停止")
