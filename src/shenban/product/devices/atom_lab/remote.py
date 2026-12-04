import io
import wave
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Literal
from uuid import UUID

from shenban.product.errors import ApiModel, ProductError

PROTOCOL = "shenban-atom-workflow-v2"
MAX_PCM_BYTES = 160_000
ACTIVE = ("queued", "running", "stopping")
RemoteAction = Literal["pair", "play_audio", "record", "upload", "discard"]
Outcome = Literal["completed", "stopped", "failed"]
Status = Literal["queued", "running", "stopping", "cancelled", "unknown", Outcome]


class Command(ApiModel):
    command_id: UUID | None = None
    action: Literal[RemoteAction, "idle", "play", "stop"] = "idle"
    duration_ms: int = 0
    sample_rate: int | None = None
    retain_local: bool = False
    keep_pcm: bool = False
    source_id: UUID | None = None


@dataclass(slots=True)
class RemoteJob:
    id: UUID
    action: RemoteAction
    duration_ms: int
    expires_at: datetime
    sample_rate: int
    retain_local: bool
    source_id: UUID | None
    playback_pcm: bytes | None
    status: Status = "queued"
    dispatched_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    keep_pcm: bool = False
    pcm: bytes | None = None
    pcm_size: int | None = None
    wav_digest: str | None = None


@dataclass(frozen=True, slots=True)
class Snapshot:
    online: bool
    last_seen_at: datetime | None
    protocol_version: str | None


def wav(pcm: bytes) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16_000)
        audio.writeframes(pcm)
    return output.getvalue()


class RemoteQueue:
    def __init__(self) -> None:
        self.history: OrderedDict[UUID, RemoteJob] = OrderedDict()
        self.current: RemoteJob | None = None

    def refresh(self, now: datetime) -> None:
        for retained in self.history.values():
            if retained.finished_at is not None and now >= retained.finished_at + timedelta(seconds=120):
                retained.pcm = None
        job = self.current
        if job is None or job.status not in ACTIVE:
            return
        if job.status == "queued" and now >= job.expires_at:
            job.status = "cancelled"
            return
        if job.dispatched_at is not None and now >= job.dispatched_at + timedelta(seconds=40):
            job.status = "unknown"

    def clear(self, job: RemoteJob) -> None:
        job.pcm = None
        job.playback_pcm = None

    def submit(self, job: RemoteJob) -> RemoteJob:
        current = self.current
        if current is not None and current.status in ACTIVE:
            raise ProductError(409, "DEVICE_BUSY", "设备正在处理另一项操作。")
        if current is not None:
            current.playback_pcm = None
        self.current = job
        self.history[job.id] = job
        while len(self.history) > 64:
            self.history.popitem(last=False)
        return replace(job)

    def take(self, now: datetime) -> Command:
        job = self.current
        if job is None or job.status != "queued":
            return Command()
        available = max(1, int((job.expires_at - now).total_seconds() * 1000))
        job.status = "running"
        job.dispatched_at = now
        return Command(
            command_id=job.id,
            action=job.action,
            duration_ms=min(job.duration_ms, available),
            sample_rate=job.sample_rate if job.action == "play_audio" else None,
            retain_local=job.retain_local,
            source_id=job.source_id,
        )

    def continuing(self, running_id: UUID, now: datetime, audio_active: bool) -> Command | None:
        job = self.history.get(running_id)
        if job is None:
            return None
        if audio_active and job.started_at is None and job.status in ("running", "stopping"):
            job.started_at = now
        if job.status == "running":
            return Command()
        return Command(command_id=running_id, action="stop", keep_pcm=job.status == "stopping" and job.keep_pcm)

    def stop(self, command_id: UUID, *, keep_pcm: bool) -> RemoteJob | None:
        job = self.history.get(command_id)
        if job is None:
            return None
        if not keep_pcm:
            self.clear(job)
        if job.status == "queued":
            job.status = "cancelled"
        elif job.status in ("running", "stopping", "unknown"):
            job.status = "stopping"
            job.keep_pcm = keep_pcm
        return replace(job)

    def complete(
        self,
        job: RemoteJob,
        now: datetime,
        outcome: Outcome,
        pcm: bytes,
        pcm_size: int | None,
        digest: str | None,
    ) -> None:
        if job.dispatched_at is None:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "此指令尚未发给设备。")
        if job.status == outcome:
            return
        if job.status not in ("running", "stopping", "unknown"):
            raise ProductError(409, "STATE_TRANSITION_INVALID", "设备指令已有完成回执。")
        if job.action == "upload" and outcome == "completed":
            source = self.history.get(job.source_id) if job.source_id else None
            if (
                source is None
                or source.wav_digest is None
                or not pcm
                or len(pcm) != source.pcm_size
                or sha256(wav(pcm)).hexdigest() != source.wav_digest
            ):
                raise ProductError(422, "VALIDATION_FAILED", "上传片段与对应的板端回执不一致。")
            source.pcm = pcm
        elif job.action == "record" and outcome in ("completed", "stopped") and (pcm_size is not None or digest):
            if (
                pcm
                or pcm_size is None
                or pcm_size < 2
                or pcm_size > MAX_PCM_BYTES
                or pcm_size % 2
                or digest is None
                or len(digest) != 64
                or any(character not in "0123456789abcdef" for character in digest)
            ):
                raise ProductError(422, "VALIDATION_FAILED", "板端录音清单无效。")
            job.pcm_size, job.wav_digest = pcm_size, digest
        elif pcm:
            raise ProductError(422, "VALIDATION_FAILED", "音频只能按指定提交指令上传。")
        if job.action == "discard" and job.source_id is not None and job.source_id in self.history:
            self.clear(self.history[job.source_id])
        job.status = outcome
        job.finished_at = now
        job.playback_pcm = None
