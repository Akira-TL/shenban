import binascii
import io
import os
import wave
from base64 import b64decode, b64encode
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field

from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.expression_sessions.playback.render import MAX_WAVE_BYTES, RenderedAudio
from shenban.product.gateway import GatewayTransport
from shenban.product.personal_voice.models import (
    PREVIEW_TEXT,
    Counter,
    JobStatus,
    Positive,
    Progress,
    Reference,
    SafetyReceipt,
    SourceSample,
    VoiceApproval,
)

CHUNK_BYTES = 192 * 1024


def unavailable() -> ProductError:
    return ProductError(503, "VOICE_SERVICE_UNAVAILABLE", "个人声线服务或适用的正式批准配置暂不可用。", retryable=True)


class TaskRef(FrozenModel):
    job_id: UUID
    approval_ref: Reference


class StageSample(TaskRef):
    sample_id: UUID
    body: str


class StageReceipt(TaskRef):
    sample_id: UUID
    stored: Literal[True]


class SubmitJob(TaskRef):
    child_id: UUID
    consent_id: UUID
    speaker_evidence_ref: Reference
    sample_rate: Positive
    samples: tuple[SourceSample, ...]


class JobReceipt(TaskRef):
    status: JobStatus
    progress: Progress | None = None
    safety: SafetyReceipt | None = None
    failed_code: Reference | None = None


class RevokeModel(TaskRef):
    model_ref: Reference
    disposal_policy_ref: Reference


class RevocationReceipt(TaskRef):
    model_ref: Reference
    status: Literal["pending", "revoked"]


class RenderRequest(TaskRef):
    model_ref: Reference
    request_id: UUID
    usage: Literal["preview", "confirmed_expression"]
    text: Annotated[str, Field(min_length=1, max_length=500)]
    expression_id: UUID | None = None
    confirmed_revision: Positive | None = None


class AudioTicket(TaskRef):
    model_ref: Reference
    request_id: UUID
    audio_ref: Reference
    mime: Literal["audio/wav"]
    traceability_ref: Reference
    byte_size: Annotated[int, Field(strict=True, gt=44, le=MAX_WAVE_BYTES)]


class ReadChunk(TaskRef):
    audio_ref: Reference
    offset: Counter
    size: Positive


class AudioChunk(TaskRef):
    audio_ref: Reference
    offset: Counter
    body: str


class VoiceGateway:
    def __init__(self, approval: VoiceApproval, token: str) -> None:
        self.approval = approval
        self.transport = GatewayTransport(approval.gateway_url, token, failure=unavailable, denied=unavailable)

    @classmethod
    def configured(cls) -> "VoiceGateway | None":
        path = os.environ.get("SHENBAN_PERSONAL_VOICE_APPROVAL")
        token = os.environ.get("SHENBAN_PERSONAL_VOICE_GATEWAY_TOKEN")
        if not path or not token or not token.isascii() or not token.isprintable() or any(c.isspace() for c in token):
            return None
        try:
            with Path(path).open("rb") as stream:
                content = stream.read(16_385)
            if len(content) > 16_384:
                return None
            approval = VoiceApproval.model_validate_json(content)
            address = urlsplit(approval.gateway_url)
            if (
                address.scheme != "https"
                or not address.hostname
                or address.username is not None
                or address.password is not None
                or "?" in approval.gateway_url
                or "#" in approval.gateway_url
                or any(c.isspace() or not c.isprintable() for c in approval.gateway_url)
            ):
                return None
            _ = address.port
        except (OSError, ValueError):
            return None
        return cls(approval, token)

    def active(self, now: datetime) -> bool:
        return self.approval.approved_at <= now < self.approval.expires_at

    def ref(self, job: UUID) -> TaskRef:
        return TaskRef(job_id=job, approval_ref=self.approval.approval_ref)

    def call[Reply: TaskRef](self, operation: str, query: TaskRef, model: type[Reply]) -> Reply:
        value = self.transport.post(operation, query, model)
        if value.job_id != query.job_id or value.approval_ref != query.approval_ref:
            raise unavailable()
        return value

    def stage(self, job: UUID, sample: UUID, wav: bytes) -> None:
        request = StageSample(
            job_id=job,
            approval_ref=self.approval.approval_ref,
            sample_id=sample,
            body=b64encode(wav).decode("ascii"),
        )
        if self.call("jobs/stage", request, StageReceipt).sample_id != sample:
            raise unavailable()

    def render(self, request: RenderRequest, verify: Callable[[], None]) -> RenderedAudio:
        if request.usage == "preview" and (request.text != PREVIEW_TEXT or request.expression_id is not None):
            raise unavailable()
        verify()
        ticket = self.call("voices/render", request, AudioTicket)
        if ticket.model_ref != request.model_ref or ticket.request_id != request.request_id:
            raise unavailable()
        payload = bytearray()
        for offset in range(0, ticket.byte_size, CHUNK_BYTES):
            verify()
            size = min(CHUNK_BYTES, ticket.byte_size - offset)
            query = ReadChunk(
                job_id=request.job_id,
                approval_ref=request.approval_ref,
                audio_ref=ticket.audio_ref,
                offset=offset,
                size=size,
            )
            result = self.call("audio/chunk", query, AudioChunk)
            if result.audio_ref != ticket.audio_ref or result.offset != offset:
                raise unavailable()
            try:
                decoded = b64decode(result.body, validate=True)
            except (ValueError, binascii.Error):
                raise unavailable() from None
            if len(decoded) != size:
                raise unavailable()
            payload.extend(decoded)
        try:
            with wave.open(io.BytesIO(payload), "rb") as reader:
                if reader.getsampwidth() != 2 or reader.getnchannels() != 1:
                    raise unavailable()
                frames, rate = reader.getnframes(), reader.getframerate()
                if not frames or not rate or len(reader.readframes(frames)) != 2 * frames:
                    raise unavailable()
                duration = (frames * 1000 + rate - 1) // rate
        except (ValueError, EOFError, wave.Error):
            raise unavailable() from None
        verify()
        return RenderedAudio(bytes(payload), duration)
