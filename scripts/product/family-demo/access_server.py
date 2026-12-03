import asyncio
import fcntl
import os
import signal
import socket
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path
from stat import S_ISDIR, S_ISREG

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from shenban.api.audio import MAX_UPLOAD_BYTES
from shenban.api.service import SpeechService
from shenban.product.app import mount_product
from shenban.web.application import ShenbanFastAPI
from shenban.web.routes import mount_web
from tests.product.family_demo.apps import local
from tests.product.family_demo.server import server
from tests.product.family_demo.workspace import HOST, ROOT, Instance

REWARD_APPROVALS = "SHENBAN_REWARD_APPROVALS_PATH"
REWARD_ASSETS = "SHENBAN_REWARD_ASSETS_DIR"


def require_private_path(path: Path, info: os.stat_result, *, directory: bool = False) -> None:
    regular = S_ISDIR(info.st_mode) if directory else S_ISREG(info.st_mode) and info.st_nlink == 1
    if not regular or info.st_uid != os.getuid() or info.st_mode & 0o077 or path.resolve(strict=True) != path:
        raise ValueError("奖励路径须由当前用户独占并位于同一私有实例")


def reward_environment(instance: Path) -> dict[str, str]:
    require_private_path(instance, instance.lstat(), directory=True)
    root = instance / "rewards"
    try:
        root_info = root.lstat()
    except FileNotFoundError:
        return {}
    require_private_path(root, root_info, directory=True)
    policy = root / "policy.json"
    assets = root / "assets"
    try:
        policy_info, assets_info = policy.lstat(), assets.lstat()
    except FileNotFoundError:
        return {}
    require_private_path(policy, policy_info)
    require_private_path(assets, assets_info, directory=True)
    for image in assets.iterdir():
        require_private_path(image, image.lstat())
    return {REWARD_APPROVALS: str(policy), REWARD_ASSETS: str(assets)}


def unavailable_audio() -> bytes:
    raise ValueError("合成联测实例没有原音示例")


def app_for(instance: Instance, frontend: Path) -> FastAPI:
    from shenban.api.backend import WhisperRecognizer

    temp = instance.directory / "speech-tmp"
    temp.mkdir(mode=0o700, exist_ok=True)
    require_private_path(temp, temp.lstat(), directory=True)
    speech = SpeechService(WhisperRecognizer(), temp)
    settings = replace(instance.settings, guardian_gateway_url=None, guardian_gateway_token=None)
    app = ShenbanFastAPI(
        openapi_url=None,
        max_body_size=MAX_UPLOAD_BYTES,
        form_limits={"max_files": 1, "max_fields": 2, "max_part_size": 1024},
    )
    for name in (REWARD_APPROVALS, REWARD_ASSETS):
        os.environ.pop(name, None)
    os.environ.update(reward_environment(instance.directory))
    mount_product(
        app,
        settings,
        engine=speech.transcribe,
        personal_engine=speech.transcribe_personal if speech.supports_personal else None,
    )
    mount_web(app, unavailable_audio, frontend_dist=frontend)

    @app.middleware("http")
    async def local_only(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not local(request, instance.manifest.http_port):
            return Response(status_code=403)
        if any(
            key.casefold() in {"token", "credential", "identityproofref", "csrftoken"} for key in request.query_params
        ):
            return Response(status_code=400)
        response = await call_next(request)
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    return app


async def serve(instance: Instance, frontend: Path) -> None:
    port = instance.manifest.http_port
    product = server(app_for(instance, frontend), port)
    endpoint = instance.directory / "control.sock"
    if endpoint.is_socket():
        endpoint.unlink()

    async def control(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            if await asyncio.wait_for(reader.readexactly(5), 2) == b"stop\n":
                product.should_exit = True
                writer.write(b"ok\n")
                await writer.drain()
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    def stop() -> None:
        product.should_exit = True

    loop = asyncio.get_running_loop()
    with socket.create_server((HOST, port)) as listener:
        control_socket = await asyncio.start_unix_server(control, path=endpoint)
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop)
        try:
            async with control_socket:
                print(f"合成联测入口 http://{HOST}:{port}/account", flush=True)
                await product.serve(sockets=[listener])
        finally:
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.remove_signal_handler(sig)
            endpoint.unlink(missing_ok=True)


def start_access(instance: Instance) -> None:
    lock_path = instance.directory / "run.lock"
    endpoint = instance.directory / "control.sock"
    if lock_path.is_symlink() or endpoint.is_symlink() or (endpoint.exists() and not endpoint.is_socket()):
        raise ValueError("实例锁和启停套接字须使用本实例路径")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.environ.update(
            {
                "HF_HOME": str(ROOT / "models/hf-cache"),
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
            }
        )
        with tempfile.TemporaryDirectory(prefix="access-web-", dir=instance.directory) as temp:
            frontend = ROOT / "frontend"
            subprocess.run(
                (
                    str(frontend / "node_modules/.bin/vite"),
                    "build",
                    "--configLoader",
                    "native",
                    "--logLevel",
                    "error",
                    "--outDir",
                    temp,
                ),
                cwd=frontend,
                env={"PATH": os.environ["PATH"], "TMPDIR": str(instance.directory)},
                check=True,
            )
            asyncio.run(serve(instance, Path(temp)))
