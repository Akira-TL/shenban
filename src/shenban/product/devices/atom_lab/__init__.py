import io
import re
import wave
from dataclasses import dataclass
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
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession, Role

Action = Literal["play", "record"]
Outcome = Literal["completed", "stopped", "failed"]
Status = Literal["queued", "running", "stopping", "cancelled", "unknown", Outcome]
SAMPLE_RATE = 16_000
MAX_PCM_BYTES = 160_000
ONLINE_WINDOW = timedelta(seconds=10)
QUEUE_WINDOW = timedelta(seconds=12)
RESULT_WINDOW = timedelta(seconds=25)
AUDIO_WINDOW = timedelta(seconds=120)
ACTIVE = ("queued", "running", "stopping")
NO_STORE = {"Cache-Control": "no-store"}


class Poll(ApiModel):
    running_id: UUID | None


class Command(ApiModel):
    command_id: UUID | None = None
    action: Literal[Action, "idle", "stop"] = "idle"
    duration_ms: int = 0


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
        self.device_job: UUID | None = None
        self.job: Job | None = None

    def online(self, now: datetime) -> bool:
        return self.last_seen is not None and now - self.last_seen < ONLINE_WINDOW

    def refresh(self, now: datetime) -> None:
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
                if self.device_job is not None or (job is not None and job.status in ACTIVE):
                    raise ProductError(409, "DEVICE_BUSY", "请等待当前操作结束。")
                self.job = Job(uuid4(), action, now)
            return self.view(now)

    def poll(self, running_id: UUID | None) -> Command:
        with self.lock:
            now = self.clock()
            self.refresh(now)
            self.last_seen = now
            self.device_job = running_id
            job = self.job
            if running_id is not None:
                if job is None or job.id != running_id or job.status != "running":
                    return Command(command_id=running_id, action="stop")
                return Command()
            if job is None or job.status != "queued":
                return Command()
            job.status = "running"
            job.dispatched_at = now
            self.device_job = job.id
            return Command(command_id=job.id, action=job.action, duration_ms=900 if job.action == "play" else 4000)

    def complete(self, command_id: UUID, outcome: Outcome, pcm: bytes) -> None:
        with self.lock:
            now = self.clock()
            self.refresh(now)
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
        output = io.BytesIO()
        with wave.open(output, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(SAMPLE_RATE)
            audio.writeframes(pcm)
        return output.getvalue()


def mount_atom_lab(
    app: FastAPI, settings: ProductSettings, guardian_id: UUID, token: str, page: Path, clock: Clock = utc_now
) -> None:
    if not settings.allow_synthetic_data or re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token) is None:
        raise ValueError("Atom Echo 联测需要合成实例和有效的专用设备密钥。")
    access = ProductAccess(settings, clock)
    lab = AtomLab(clock)
    router = APIRouter(prefix="/api/v1/atom-lab")
    expected_auth = f"Bearer {token}".encode()

    def guardian(session: ActiveSession) -> None:
        user = session.identity
        if (
            user.user_id != str(guardian_id)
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
    def lab_page() -> FileResponse:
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
        return lab.poll(body.running_id)

    @router.post("/device/result/{command_id}", status_code=204)
    async def result(command_id: UUID, request: Request) -> Response:
        device(request)
        outcome = request.headers.get("x-atom-result")
        if outcome not in ("completed", "stopped", "failed"):
            raise ProductError(422, "VALIDATION_FAILED", "缺少有效的设备结果。")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_PCM_BYTES:
                raise ProductError(413, "PAYLOAD_TOO_LARGE", "采音回执超过本次联测的容量。")
            body.extend(chunk)
        lab.complete(command_id, cast(Outcome, outcome), bytes(body))
        return Response(status_code=204, headers=NO_STORE)

    app.include_router(router)
