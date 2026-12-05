import argparse
import asyncio
import fcntl
import hmac
import inspect
import json
import logging
import os
import re
import select
import shutil
import signal
import sqlite3
import stat
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import Field, RootModel, StringConstraints, ValidationError
from service import MAX_SAMPLE_BYTES, VoiceDemo
from starlette.requests import ClientDisconnect
from state import MAX_SAMPLES

from shenban.product.personal_voice.gateway import (
    MAX_VOICE_APPROVAL_BYTES,
    ReadChunk,
    RenderRequest,
    RevokeModel,
    StageSample,
    SubmitJob,
    TaskRef,
    VoiceApproval,
)
from shenban.product.report_authority.policy import load_approval_document

HOST = "127.0.0.1"
STAGE_BODY_BYTES = 4 * ((MAX_SAMPLE_BYTES + 2) // 3) + 4096
METADATA_BYTES = 64 * 1024
LOG = logging.getLogger(__name__)
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class SampleDigests(RootModel[Annotated[tuple[Digest, ...], Field(max_length=512)]]):
    pass


def verify_keys(pairs: list[tuple[str, object]]) -> None:
    if len({name for name, _ in pairs}) != len(pairs):
        raise ValueError


async def read_query[Query: TaskRef](request: Request, model: type[Query], limit: int) -> Query:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(415, "请求须采用 JSON")
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > limit:
                raise HTTPException(413, "请求超过大小上限")
            body.extend(chunk)
        json.loads(body, object_pairs_hook=verify_keys)
        return model.model_validate_json(body, strict=True)
    except (ValueError, RecursionError, ClientDisconnect):
        raise HTTPException(422, "请求字段无效") from None


async def expire_tickets(demo: VoiceDemo) -> None:
    while True:
        await asyncio.sleep(30)
        try:
            with demo.state.db:
                demo.state.expire_audio()
        except sqlite3.Error as error:
            LOG.error("音频票据清理失败 reason=%s", type(error).__name__)


def make_app(demo: VoiceDemo) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        cleanup = asyncio.create_task(expire_tickets(demo))
        try:
            yield
        finally:
            cleanup.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup
            await demo.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    def bind[Query: TaskRef, Reply: TaskRef](
        path: str,
        model: type[Query],
        action: Callable[[Query], Reply | Awaitable[Reply]],
        limit: int = METADATA_BYTES,
    ) -> None:
        @app.post(path)
        async def endpoint(request: Request) -> Response:
            credentials = request.headers.getlist("authorization")
            if (
                request.client is None
                or request.client.host != HOST
                or len(credentials) != 1
                or not hmac.compare_digest(credentials[0].encode("latin-1"), b"Bearer " + demo.token)
            ):
                raise HTTPException(401, "网关凭证无效")
            query = await read_query(request, model, limit)
            try:
                pending = action(query)
                reply = await pending if inspect.isawaitable(pending) else pending
            except (OSError, sqlite3.Error) as error:
                LOG.error("网关实例存储操作失败 endpoint=%s reason=%s", path, type(error).__name__)
                raise HTTPException(503, "演示网关存储暂不可用") from None
            return Response(
                reply.model_dump_json(by_alias=True),
                media_type="application/json",
                headers={"Cache-Control": "no-store"},
            )

    bind("/jobs/stage", StageSample, demo.stage, STAGE_BODY_BYTES)
    bind("/jobs/submit", SubmitJob, demo.submit)
    bind("/jobs/status", TaskRef, demo.status)
    bind("/jobs/cancel", TaskRef, demo.cancel)
    bind("/voices/render", RenderRequest, demo.render)
    bind("/audio/chunk", ReadChunk, demo.chunk)
    bind("/voices/revoke", RevokeModel, demo.revoke)
    return app


def private_dir(path: Path, *, create: bool = False) -> Path:
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError(f"实例目录须由当前用户持有并禁止其他用户访问：{path}")
    return path


def regular_file(path: Path) -> Path:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o022:
        raise ValueError(f"实例文件须为受保护的普通文件：{path.name}")
    return path


def read_token(path: Path) -> bytes:
    with regular_file(path).open("rb") as stream:
        payload = stream.read(4097)
    token = payload.removesuffix(b"\n").removesuffix(b"\r")
    if len(payload) > 4096 or not token or any(not 33 <= value <= 126 for value in token):
        raise ValueError("网关凭证格式无效")
    return token


def read_digests(path: Path) -> frozenset[str]:
    with regular_file(path).open("rb") as stream:
        payload = stream.read(METADATA_BYTES + 1)
    if len(payload) > METADATA_BYTES:
        raise ValueError("参考音登记超过文件大小上限")
    return frozenset(SampleDigests.model_validate_json(payload).root)


def listen_port(approval: VoiceApproval) -> int:
    address = re.fullmatch(r"https://127\.0\.0\.1:([1-9][0-9]{0,4})", approval.gateway_url)
    if approval.data_origin != "synthetic" or address is None or int(address[1]) > 65535:
        raise ValueError("仅接受合成资料批准及 https://127.0.0.1:<port> 网关地址")
    if approval.minimum_samples > MAX_SAMPLES:
        raise ValueError("批准的样本数量超过实例支持的上限")
    return int(address[1])


@contextmanager
def instance_lock(path: Path) -> Iterator[None]:
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+", encoding="ascii") as lock:
        regular_file(path)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("该私有目录已有运行中的网关") from None
        lock.seek(0)
        lock.truncate()
        lock.write(str(os.getpid()))
        lock.flush()
        try:
            yield
        finally:
            lock.seek(0)
            lock.truncate()


def serve(instance: Path) -> None:
    approval = load_approval_document(instance / "approval.json", VoiceApproval, max_bytes=MAX_VOICE_APPROVAL_BYTES)
    digests = read_digests(instance / "sample-digests.json")
    port = listen_port(approval)
    token = read_token(instance / "gateway-token")
    cert = regular_file(instance / "tls.crt")
    key = regular_file(instance / "tls.key")
    data = private_dir(instance / "data", create=True)
    with instance_lock(data / "gateway.lock"):
        logs = private_dir(instance / "logs", create=True)
        log_file = logs / "gateway.log"
        for path in (data / "state.sqlite3", data / "state.sqlite3-journal", log_file, logs / "gateway.log.1"):
            if path.exists() or path.is_symlink():
                regular_file(path)
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
            handlers=[RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=1, encoding="utf-8")],
        )
        private_dir(data / "models", create=True)
        work = private_dir(data / "work", create=True)
        shutil.rmtree(work)
        private_dir(work, create=True)
        demo = VoiceDemo(data, approval, digests, token)
        try:
            demo.recover()
            uvicorn.run(
                make_app(demo),
                host=HOST,
                port=port,
                workers=1,
                proxy_headers=False,
                ssl_certfile=str(cert),
                ssl_keyfile=str(key),
                access_log=False,
                log_config=None,
                ws="none",
                limit_concurrency=24,
                timeout_graceful_shutdown=5,
            )
        finally:
            demo.state.db.close()


def stop(instance: Path) -> None:
    path = instance / "data" / "gateway.lock"
    if not path.exists():
        return
    private_dir(path.parent)
    with regular_file(path).open("r", encoding="ascii") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pid_text = lock.read(32)
        else:
            return
    if not re.fullmatch(r"[1-9][0-9]{0,9}", pid_text):
        raise ValueError("运行记录尚未写入有效的进程标识")
    pid = int(pid_text)
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        try:
            arguments = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\x00")[:-1]
            expected = [os.fsencode(Path(__file__).resolve()), b"serve", os.fsencode(instance)]
            if arguments[-3:] != expected:
                raise ValueError("运行记录与当前实例不匹配")
            signal.pidfd_send_signal(fd, signal.SIGTERM)
        except (FileNotFoundError, ProcessLookupError):
            return
        if not select.select([fd], [], [], 15)[0]:
            raise RuntimeError("等待网关停止超时")
    finally:
        os.close(fd)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("serve", "stop"))
    parser.add_argument("instance", type=Path)
    arguments = parser.parse_args()
    os.umask(0o077)
    try:
        instance = private_dir(arguments.instance.resolve(strict=True))
        if arguments.operation == "serve":
            serve(instance)
        else:
            stop(instance)
    except ValidationError:
        print("声线网关：批准配置或参考音登记格式无效", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        print(f"声线网关：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
