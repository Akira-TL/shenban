import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from secrets import compare_digest
from threading import Lock
from typing import Literal, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.responses import FileResponse

from shenban.product.access import ProductAccess
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.devices.atom_lab.remote import (
    MAX_PCM_BYTES,
    PROTOCOL,
    Command,
    Outcome,
    RemoteAction,
    RemoteJob,
    RemoteQueue,
    Snapshot,
    Status,
    wav,
)
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import DEMO_PORTAL_TOKEN_PREFIX, ActiveSession, Role

Action = Literal["play", "record"]
ONLINE_WINDOW = timedelta(seconds=10)
QUEUE_WINDOW = timedelta(seconds=12)
RESULT_WINDOW = timedelta(seconds=25)
AUDIO_WINDOW = timedelta(seconds=120)
ACTIVE = ("queued", "running", "stopping")
NO_STORE = {"Cache-Control": "no-store"}


class Poll(ApiModel):
    running_id: UUID | None
    protocol_version: str | None = None
    recording_active: bool = False
    playback_active: bool = False


class ActionRequest(ApiModel):
    action: Literal[Action, "stop"]


class JobView(ApiModel):
    id: UUID
    action: Action
    status: Status
    audio_available: bool
    sample_count: int | None


class State(ApiModel):
    online: bool
    last_seen_at: datetime | None
    job: JobView | None


@dataclass(slots=True)
class Job:
    id: UUID
    action: Action
    created_at: datetime
    status: Status = "queued"
    dispatched_at: datetime | None = None
    finished_at: datetime | None = None
    stop_requested: bool = False
    pcm: bytes | None = None


class AtomLab:
    def __init__(self, clock: Clock = utc_now) -> None:
        self.clock = clock
        self.lock = Lock()
        self.last_seen: datetime | None = None
        self.protocol_version: str | None = None
        self.device_job: UUID | None = None
        self.job: Job | None = None
        self.remote = RemoteQueue()

    def online(self, now: datetime) -> bool:
        return self.last_seen is not None and now - self.last_seen < ONLINE_WINDOW

    def refresh(self, now: datetime) -> None:
        self.remote.refresh(now)
        job = self.job
        if job is None:
            return
        if job.status == "queued" and now - job.created_at >= QUEUE_WINDOW:
            job.status = "unknown"
        if job.status in ("running", "stopping") and job.dispatched_at is not None:
            if now - job.dispatched_at >= RESULT_WINDOW:
                job.status = "unknown"
        if job.pcm is not None and job.finished_at is not None and now - job.finished_at >= AUDIO_WINDOW:
            job.pcm = None

    def view(self, now: datetime) -> State:
        job = self.job
        return State(
            online=self.online(now),
            last_seen_at=self.last_seen,
            job=JobView(
                id=job.id,
                action=job.action,
                status=job.status,
                audio_available=job.pcm is not None,
                sample_count=len(job.pcm) // 2 if job.pcm is not None else None,
            )
            if job is not None
            else None,
        )

    def state(self) -> State:
        with self.lock:
            now = self.clock()
            self.refresh(now)
            return self.view(now)

    def snapshot(self) -> Snapshot:
        with self.lock:
            now = self.clock()
            self.refresh(now)
            return Snapshot(self.online(now), self.last_seen, self.protocol_version)

    def start_remote(
        self,
        command_id: UUID,
        action: RemoteAction,
        duration_ms: int,
        *,
        expires_at: datetime,
        audio_pcm: bytes | None = None,
        sample_rate: int = 24000,
        retain_local: bool = False,
        source_id: UUID | None = None,
    ) -> RemoteJob:
        with self.lock:
            now = self.clock()
            self.refresh(now)
            previous = self.remote.history.get(command_id)
            if previous is not None:
                if previous.action != action or previous.source_id != source_id:
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原设备指令已绑定其他操作。")
                return replace(previous)
            if not self.online(now) or self.protocol_version != PROTOCOL:
                raise ProductError(409, "DEVICE_OFFLINE", "支持产品联测的 Atom Echo 尚未上线。")
            if expires_at <= now:
                raise ProductError(409, "STATE_TRANSITION_INVALID", "设备指令已过期。")
            if self.device_job is not None or (self.job is not None and self.job.status in ACTIVE):
                raise ProductError(409, "DEVICE_BUSY", "正在执行设备操作。")
            return self.remote.submit(
                RemoteJob(command_id, action, duration_ms, expires_at, sample_rate, retain_local, source_id, audio_pcm)
            )

    def read_remote(self, command_id: UUID) -> RemoteJob | None:
        with self.lock:
            self.refresh(self.clock())
            job = self.remote.history.get(command_id)
            return replace(job) if job else None

    def stop_remote(self, command_id: UUID, *, keep_pcm: bool = False) -> RemoteJob | None:
        with self.lock:
            self.refresh(self.clock())
            return self.remote.stop(command_id, keep_pcm=keep_pcm)

    def device_audio(self, command_id: UUID) -> bytes:
        with self.lock:
            self.refresh(self.clock())
            job = self.remote.history.get(command_id)
            if job is None or job.action != "play_audio" or job.status != "running" or job.playback_pcm is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "对应播报片段已失效。")
            return job.playback_pcm

    def submit(self, action: Literal[Action, "stop"]) -> State:
        with self.lock:
            now = self.clock()
            self.refresh(now)
            job = self.job
            if action == "stop":
                if job is None or job.status not in ACTIVE:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "当前没有可停止的操作。")
                job.stop_requested = True
                job.status = "cancelled" if job.status == "queued" else "stopping"
            else:
                if not self.online(now):
                    raise ProductError(409, "DEVICE_OFFLINE", "Atom Echo 尚未连接。")
                remote = self.remote.current
                if (
                    self.device_job is not None
                    or (job is not None and job.status in ACTIVE)
                    or (remote is not None and remote.status in ACTIVE)
                ):
                    raise ProductError(409, "DEVICE_BUSY", "请等待当前操作结束。")
                self.job = Job(uuid4(), action, now)
            return self.view(now)

    def poll(
        self, running_id: UUID | None, *, protocol_version: str | None = None, audio_active: bool = False
    ) -> Command:
        with self.lock:
            now = self.clock()
            self.refresh(now)
            self.last_seen = now
            self.protocol_version = protocol_version
            self.device_job = running_id
            job = self.job
            if running_id is not None:
                command = self.remote.continuing(running_id, now, audio_active)
                if command is not None:
                    return command
                if job is None or job.id != running_id or job.status != "running":
                    return Command(command_id=running_id, action="stop")
                return Command()
            if job is None or job.status not in ACTIVE:
                result = self.remote.take(now) if self.protocol_version == PROTOCOL else Command()
                self.device_job = result.command_id
                return result
            if job.status != "queued":
                return Command()
            job.status = "running"
            job.dispatched_at = now
            self.device_job = job.id
            return Command(command_id=job.id, action=job.action, duration_ms=900 if job.action == "play" else 4000)

    def complete(
        self, command_id: UUID, outcome: Outcome, pcm: bytes, pcm_size: int | None = None, digest: str | None = None
    ) -> None:
        with self.lock:
            now = self.clock()
            self.refresh(now)
            remote = self.remote.history.get(command_id)
            if remote is not None:
                self.remote.complete(remote, now, outcome, pcm, pcm_size, digest)
                self.last_seen = now
                if self.device_job == command_id:
                    self.device_job = None
                return
            job = self.job
            if job is None or job.id != command_id or job.dispatched_at is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "原联测指令已失效。")
            if job.status == outcome:
                return
            if job.status not in ("running", "stopping", "unknown"):
                raise ProductError(409, "STATE_TRANSITION_INVALID", "联测指令已有终态回执。")
            if job.action == "record" and outcome == "completed":
                if not pcm or len(pcm) % 2 or len(pcm) > MAX_PCM_BYTES:
                    raise ProductError(422, "VALIDATION_FAILED", "采音回执须含有效的 16 位单声道样本。")
                if not job.stop_requested:
                    job.pcm = pcm
            elif pcm:
                raise ProductError(422, "VALIDATION_FAILED", "此回执不接收音频。")
            job.status = outcome
            job.finished_at = now
            self.last_seen = now
            if self.device_job == command_id:
                self.device_job = None

    def audio(self, command_id: UUID) -> bytes:
        with self.lock:
            self.refresh(self.clock())
            if self.job is None or self.job.id != command_id or self.job.pcm is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "联测录音已不可用。")
            pcm = self.job.pcm
        return wav(pcm)


def mount_atom_lab(
    app: FastAPI,
    settings: ProductSettings,
    guardian_id: UUID,
    token: str,
    page: Path,
    clock: Clock = utc_now,
    *,
    shared_lab: AtomLab | None = None,
) -> None:
    if not settings.allow_synthetic_data or re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token) is None:
        raise ValueError("Atom Echo 联测需要合成实例和有效的专用设备密钥。")
    access = ProductAccess(settings, clock)
    lab = shared_lab if shared_lab is not None else AtomLab(clock)
    router = APIRouter(prefix="/api/v1/atom-lab")
    expected_auth = f"Bearer {token}".encode()

    def guardian(session: ActiveSession) -> None:
        user = session.identity
        if (
            session.demo_portal
            or user.user_id != str(guardian_id)
            or user.identity_provider != "local_research"
            or Role.GUARDIAN not in user.roles
            or Role.CHILD in user.roles
        ):
            raise ProductError(403, "GRANT_DENIED", "当前会话没有此联测设备的权限。")

    def device(request: Request) -> None:
        provided = request.headers.getlist("authorization")
        if len(provided) != 1 or not compare_digest(provided[0].encode(), expected_auth):
            raise ProductError(401, "DEVICE_AUTH_REQUIRED", "无法核验联测设备。")

    @app.get("/atom-lab", include_in_schema=False)
    def lab_page(request: Request) -> FileResponse:
        cookie = request.cookies.get(settings.cookie_name, "")
        if cookie.startswith(DEMO_PORTAL_TOKEN_PREFIX):
            guardian(access.session(request))
        return FileResponse(page, headers=NO_STORE)

    @router.get("/state")
    def state(request: Request, response: Response) -> State:
        guardian(access.session(request))
        response.headers.update(NO_STORE)
        return lab.state()

    @router.post("/actions")
    def action(body: ActionRequest, request: Request, response: Response) -> State:
        guardian(access.write(request))
        response.headers.update(NO_STORE)
        return lab.submit(body.action)

    @router.get("/audio/{command_id}")
    def audio(command_id: UUID, request: Request) -> Response:
        guardian(access.session(request))
        return Response(lab.audio(command_id), media_type="audio/wav", headers=NO_STORE)

    @router.post("/device/poll")
    def poll(body: Poll, request: Request, response: Response) -> Command:
        device(request)
        response.headers.update(NO_STORE)
        return lab.poll(
            body.running_id,
            protocol_version=body.protocol_version,
            audio_active=body.recording_active or body.playback_active,
        )

    @router.get("/device/audio/{command_id}")
    def device_audio(command_id: UUID, request: Request) -> Response:
        device(request)
        return Response(lab.device_audio(command_id), media_type="application/octet-stream", headers=NO_STORE)

    @router.post("/device/result/{command_id}", status_code=204)
    async def result(command_id: UUID, request: Request) -> Response:
        device(request)
        outcome = request.headers.get("x-atom-result")
        if outcome not in ("completed", "stopped", "failed"):
            raise ProductError(422, "VALIDATION_FAILED", "缺少有效的设备结果。")
        size = request.headers.get("x-atom-pcm-bytes")
        if size is not None and (not size.isascii() or not size.isdecimal() or len(size) > 6):
            raise ProductError(422, "VALIDATION_FAILED", "板端录音样本数无效。")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_PCM_BYTES:
                raise ProductError(413, "PAYLOAD_TOO_LARGE", "采音回执超过本次联测的容量。")
            body.extend(chunk)
        lab.complete(
            command_id,
            cast(Outcome, outcome),
            bytes(body),
            int(size) if size is not None else None,
            request.headers.get("x-atom-wav-sha256"),
        )
        return Response(status_code=204, headers=NO_STORE)

    app.include_router(router)
