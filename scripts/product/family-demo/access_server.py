import asyncio
import fcntl
import os
import re
import signal
import socket
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from urllib.parse import urlsplit

from capture import SCANNER_VARIABLE, checked_scanner_socket
from fastapi import FastAPI, Request, Response
from portal import mount_demo_portal
from pydantic import AwareDatetime, SecretStr
from starlette.middleware.base import RequestResponseEndpoint

from shenban.api.audio import MAX_UPLOAD_BYTES
from shenban.api.service import SpeechService
from shenban.product.app import mount_product
from shenban.product.database import utc_now
from shenban.product.devices.atom_lab import AtomLab, mount_atom_lab
from shenban.product.devices.atom_lab.gateway import AtomDeviceAdapter
from shenban.product.devices.models import DevicePolicy
from shenban.product.errors import ApiModel
from shenban.web.application import ShenbanFastAPI
from shenban.web.routes import mount_web
from tests.product.family_demo.apps import local
from tests.product.family_demo.server import server
from tests.product.family_demo.workspace import HOST, ROOT, Instance

REWARD_APPROVALS = "SHENBAN_REWARD_APPROVALS_PATH"
REWARD_ASSETS = "SHENBAN_REWARD_ASSETS_DIR"
DEVICE_VARIABLES = (
    "SHENBAN_DEVICE_ADAPTER_URL",
    "SHENBAN_DEVICE_ADAPTER_TOKEN",
    "SHENBAN_DEVICE_RECEIPT_KEY",
    "SHENBAN_DEVICE_POLICY_PATH",
    "SHENBAN_DEVICE_ALLOW_SYNTHETIC",
)
DEMO_MARK_ASSET = "shenban-demo-mark.css"
DEMO_MARK = '<aside class="shenban-demo-mark">合成演示</aside>'


class DeviceAccess(ApiModel):
    adapter_url: str
    adapter_token: SecretStr
    receipt_key_hex: SecretStr
    policy_file: Path
    valid_until: AwareDatetime


def https_authority(origin: str | None) -> str | None:
    if origin is None:
        return None
    parsed = urlsplit(origin)
    if (
        parsed.scheme != "https"
        or parsed.path not in ("", "/")
        or "?" in origin
        or "#" in origin
        or re.fullmatch(r"(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]+)?", parsed.netloc) is None
        or parsed.port == 0
    ):
        raise ValueError("手机联测须使用完整的 HTTPS 来源地址")
    authority = parsed.netloc.lower()
    return authority.rsplit(":", 1)[0] if parsed.port == 443 else authority


def accept_access(request: Request, port: int, authority: str | None) -> bool:
    if authority is None:
        return local(request, port)
    if (
        request.client is None
        or request.client.host != HOST
        or request.headers.getlist("host") != [authority]
        or request.headers.getlist("x-forwarded-proto") != ["https"]
    ):
        return False
    request.scope["scheme"] = "https"
    return True


def require_private_path(path: Path, info: os.stat_result, *, directory: bool = False) -> None:
    regular = S_ISDIR(info.st_mode) if directory else S_ISREG(info.st_mode) and info.st_nlink == 1
    if not regular or info.st_uid != os.getuid() or info.st_mode & 0o077 or path.resolve(strict=True) != path:
        raise ValueError("路径须由当前用户独占且不能经符号链接")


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


def device_environment(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    path = path.absolute()
    require_private_path(path, path.lstat())
    try:
        config = DeviceAccess.model_validate_json(path.read_bytes())
        target = urlsplit(config.adapter_url)
        token = config.adapter_token.get_secret_value()
        key = bytes.fromhex(config.receipt_key_hex.get_secret_value())
        policy_path = (path.parent / config.policy_file).absolute()
        require_private_path(policy_path, policy_path.lstat())
        policy = DevicePolicy.model_validate_json(policy_path.read_bytes(), strict=True)
    except (OSError, ValueError):
        raise ValueError("设备接入文件或批准的设备策略无效") from None
    now = utc_now()
    if (
        target.scheme != "https"
        or not target.hostname
        or target.username is not None
        or target.password is not None
        or target.query
        or target.fragment
        or not token
        or len(key) < 32
        or min(config.valid_until, policy.valid_until) <= now
    ):
        raise ValueError("设备联测须配置获准的 HTTPS 适配器及有效的回执密钥")
    return dict(zip(DEVICE_VARIABLES, (config.adapter_url, token, key.hex(), str(policy_path), "1"), strict=True))


def mark_demo_pages(frontend: Path) -> None:
    asset = frontend / "assets" / DEMO_MARK_ASSET
    asset.write_text(Path(__file__).with_name("demo_mark.css").read_text(encoding="utf-8"), encoding="utf-8")
    link = f'<link rel="stylesheet" href="/assets/{DEMO_MARK_ASSET}">'
    for document in frontend.rglob("*.html"):
        markup = document.read_text(encoding="utf-8")
        head = re.search(r"</head\s*>", markup, re.IGNORECASE)
        body = re.search(r"<body(?:\s+[^>]*?)?>", markup, re.IGNORECASE)
        if head is None or body is None or head.end() > body.start():
            raise ValueError("演示页面缺少可标记的 HTML 结构")
        prepared = markup[: head.start()] + link + markup[head.start() : body.end()] + DEMO_MARK
        document.write_text(prepared + markup[body.end() :], encoding="utf-8")


def app_for(
    instance: Instance,
    frontend: Path,
    device_config: Path | None,
    scanner_socket: Path | None,
    authority: str | None,
) -> FastAPI:
    from shenban.api.backend import WhisperRecognizer

    temp = instance.directory / "speech-tmp"
    temp.mkdir(mode=0o700, exist_ok=True)
    require_private_path(temp, temp.lstat(), directory=True)
    speech = SpeechService(WhisperRecognizer(), temp)
    settings = replace(
        instance.settings,
        guardian_gateway_url=None,
        guardian_gateway_token=None,
        secure_cookie=authority is not None or instance.settings.secure_cookie,
    )
    app = ShenbanFastAPI(
        openapi_url=None,
        max_body_size=MAX_UPLOAD_BYTES,
        form_limits={"max_files": 1, "max_fields": 2, "max_part_size": 1024},
    )
    for name in (
        REWARD_APPROVALS,
        REWARD_ASSETS,
        *DEVICE_VARIABLES,
        SCANNER_VARIABLE,
        "SHENBAN_RECORDING_TEST_RETENTION_SECONDS",
    ):
        os.environ.pop(name, None)
    os.environ.update(reward_environment(instance.directory))
    os.environ.update(device_environment(device_config))
    if scanner_socket is not None:
        os.environ[SCANNER_VARIABLE] = str(scanner_socket)
    atom_token = instance.directory / "private" / "atom-lab-token"
    atom_adapter = None
    try:
        token_info = atom_token.lstat()
    except FileNotFoundError:
        pass
    else:
        require_private_path(atom_token, token_info)
        token = atom_token.read_text(encoding="ascii").strip()
        lab = AtomLab()
        mount_atom_lab(
            app,
            settings,
            instance.manifest.owner.inviter_id,
            token,
            frontend / "pages/atom-lab/index.html",
            shared_lab=lab,
        )
        valid_until = instance.manifest.policy.valid_until
        if device_config is None and valid_until is not None:
            atom_adapter = AtomDeviceAdapter(lab, instance.directory.name, valid_until, token.encode())
    mount_product(
        app,
        settings,
        engine=speech.transcribe,
        personal_engine=speech.transcribe_personal if speech.supports_personal else None,
        device_adapter=atom_adapter,
    )
    mount_demo_portal(app, settings, instance.directory, frontend)
    mount_web(app, unavailable_audio, frontend_dist=frontend)

    @app.middleware("http")
    async def access_boundary(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not accept_access(request, instance.manifest.http_port, authority):
            return Response(status_code=403)
        if any(
            key.casefold() in {"token", "credential", "identityproofref", "csrftoken"} for key in request.query_params
        ):
            return Response(status_code=400)
        response = await call_next(request)
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    return app


async def serve(
    instance: Instance,
    frontend: Path,
    device_config: Path | None,
    scanner_socket: Path | None,
    authority: str | None,
) -> None:
    port = instance.manifest.http_port
    product = server(app_for(instance, frontend, device_config, scanner_socket, authority), port)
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
                address = f"https://{authority}" if authority else f"http://{HOST}:{port}"
                print(f"合成联测入口 {address}/account", flush=True)
                await product.serve(sockets=[listener])
        finally:
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.remove_signal_handler(sig)
            endpoint.unlink(missing_ok=True)


def start_access(
    instance: Instance,
    device_config: Path | None = None,
    *,
    scanner_socket: Path | None = None,
    https_origin: str | None = None,
) -> None:
    scanner_socket = checked_scanner_socket(scanner_socket)
    authority = https_authority(https_origin)
    lock_path = instance.directory / "run.lock"
    endpoint = instance.directory / "control.sock"
    if lock_path.is_symlink() or endpoint.is_symlink() or (endpoint.exists() and not endpoint.is_socket()):
        raise ValueError("实例锁和启停套接字须使用本实例路径")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        log_directory = ROOT / "logs/family-demo"
        if log_directory.resolve() != log_directory:
            raise ValueError("联测运行日志须保存在项目日志目录的实际路径")
        log_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        log_path = log_directory / f"{instance.directory.name}.access.log"
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        with os.fdopen(os.open(log_path, flags, 0o600), "a", buffering=1, encoding="utf-8") as log:
            require_private_path(log_path, os.fstat(log.fileno()))
            print(f"联测运行日志 {log_path}", flush=True)
            print(f"{utc_now().isoformat()} 准备演示页面", file=log)
            os.environ.update(
                {
                    "HF_HOME": str(ROOT / "models/hf-cache"),
                    "HF_HUB_OFFLINE": "1",
                    "TRANSFORMERS_OFFLINE": "1",
                }
            )
            try:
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
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        check=True,
                    )
                    prepared = Path(temp)
                    mark_demo_pages(prepared)
                    print(f"{utc_now().isoformat()} 演示页面已构建，启动本机入口", file=log)
                    asyncio.run(serve(instance, prepared, device_config, scanner_socket, authority))
            except Exception as error:
                print(f"{utc_now().isoformat()} 联测入口异常退出 {type(error).__name__}", file=log)
                raise
            else:
                print(f"{utc_now().isoformat()} 联测入口已停止", file=log)
