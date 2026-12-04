import io
import wave
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from threading import Lock
from typing import Literal, Protocol
from uuid import UUID, uuid5

import numpy as np

from shenban.product.devices.adapter import DeviceTarget, unavailable
from shenban.product.devices.atom_lab.remote import MAX_PCM_BYTES, RemoteAction, RemoteJob
from shenban.product.devices.bindings import DeviceMediaConfirmation, MediaReceiptInput, MediaReceiptQuery
from shenban.product.devices.media import playback as play
from shenban.product.devices.media import recording_contract as record
from shenban.product.devices.models import Telemetry
from shenban.product.errors import ApiModel, ProductError
from shenban.product.expression_sessions.playback.render import MAX_WAVE_BYTES
from shenban.product.recording_uploads.codec import canonical_header, duration_ms
from shenban.product.recordings.limits import MIN_DURATION_MS, PCM_BYTES_PER_MILLISECOND, PCM_HEADER_BYTES

PLAY_RATE = 24_000
RECORD_RATE = 16_000
MAX_CAPTURE_MS = 4_000
CACHE_WINDOW = timedelta(seconds=120)
REJECTIONS = {"DEVICE_BUSY", "DEVICE_OFFLINE", "STATE_TRANSITION_INVALID", "RESOURCE_EXPIRED", "MEDIA_UNSUPPORTED"}
Address = tuple[UUID, UUID, str, str]
Scope = tuple[Address, int]
PlaybackDelivery = Literal["accepted", "pending", "rejected", "unknown"]
PlaybackEvent = Literal["started", "ended", "stopped", "failed"]
RecordingState = Literal["pending", "recording", "stopped", "rejected", "unknown"]


class MediaRemote(Protocol):
    def start_remote(
        self,
        command_id: UUID,
        action: RemoteAction,
        duration_ms: int,
        *,
        expires_at: datetime,
        audio_pcm: bytes | None = None,
        sample_rate: int = PLAY_RATE,
        retain_local: bool = False,
        source_id: UUID | None = None,
    ) -> RemoteJob: ...

    def stop_remote(self, command_id: UUID, *, keep_pcm: bool = False) -> RemoteJob | None: ...

    def read_remote(self, command_id: UUID) -> RemoteJob | None: ...


@dataclass(slots=True)
class Staging:
    sha256: str
    byte_size: int
    device_revision: int
    valid_until: datetime
    data: bytearray = field(default_factory=bytearray, repr=False)
    lengths: dict[int, int] = field(default_factory=dict)


@dataclass(slots=True)
class PlaybackOrder:
    request: play.PlaybackCommand
    rejected: bool = False


@dataclass(slots=True)
class Playback:
    scope: Scope
    sequence: int = 0
    start: play.PlaybackCommand | None = None
    issued_at: datetime | None = None
    duration_ms: int = 0
    events: list[tuple[MediaReceiptInput, datetime]] = field(default_factory=list)


@dataclass(slots=True)
class Capture:
    scope: Scope
    device_revision: int
    begin: record.BeginRecording | None = None
    end: record.EndRecording | None = None
    issued_at: datetime | None = None
    stop_at: datetime | None = None
    duration_ms: int = 0
    start_rejected: bool = False
    upload_at: datetime | None = None
    discard_queued: bool = False
    observations: dict[int, record.RecordingObservation] = field(default_factory=dict)


def address(target: DeviceTarget) -> Address:
    return target.binding_id, target.device_id, target.protocol_version, target.adapter_ref


def scope(target: play.PlaybackTarget | record.RecordingTarget) -> Scope:
    return address(target), target.binding_revision


def reply(target: DeviceTarget) -> play.DeviceReply:
    return play.DeviceReply(
        binding_id=target.binding_id, device_id=target.device_id, protocol_version=target.protocol_version
    )


def mismatch() -> ProductError:
    return ProductError(409, "IDEMPOTENCY_MISMATCH", "原设备操作编号已绑定不同的请求。")


def unconfirmed() -> ProductError:
    return ProductError(409, "DEVICE_RECEIPT_UNCONFIRMED", "设备音频回执尚未核实，请重试原请求。", retryable=True)


def connected(target: play.PlaybackTarget | record.RecordingTarget, telemetry: Telemetry, now: datetime) -> bool:
    return (
        telemetry.connection == "connected"
        and telemetry.observed_at <= now
        and target.expected_device_revision == telemetry.device_revision
    )


def playback_pcm(payload: bytearray) -> tuple[bytes, int, int]:
    try:
        with wave.open(io.BytesIO(payload), "rb") as audio:
            frames, rate = audio.getnframes(), audio.getframerate()
            if (audio.getnchannels(), audio.getsampwidth(), audio.getcomptype()) != (1, 2, "NONE"):
                raise ValueError
            if frames <= 0 or not 8_000 <= rate <= 48_000:
                raise ValueError
            output_rate = PLAY_RATE
            if rate == RECORD_RATE or frames * PLAY_RATE * 2 > MAX_PCM_BYTES * rate:
                output_rate = RECORD_RATE
            count = (frames * output_rate + rate - 1) // rate
            if 2 * count > MAX_PCM_BYTES:
                raise ValueError
            pcm = audio.readframes(frames + 1)
            if len(pcm) != 2 * frames:
                raise ValueError
    except (EOFError, ValueError, wave.Error):
        raise ProductError(415, "MEDIA_UNSUPPORTED", "Atom Echo 无法完整播报该单声道 16 位 PCM WAV 音频。") from None
    if rate != output_rate:
        samples = np.frombuffer(pcm, dtype="<i2")
        positions = np.arange(count, dtype=np.float64) * (rate / output_rate)
        pcm = np.rint(np.interp(positions, np.arange(frames), samples)).astype("<i2").tobytes()
    return pcm, output_rate, (frames * 1000 + rate - 1) // rate


class AtomMedia:
    def __init__(self, remote: MediaRemote) -> None:
        self.remote = remote
        self.lock = Lock()
        self.playbacks: dict[UUID, Playback] = {}
        self.staged: dict[UUID, Staging] = {}
        self.orders: dict[UUID, PlaybackOrder] = {}
        self.captures: dict[UUID, Capture] = {}

    def call(self, operation: str, request: ApiModel, now: datetime, telemetry: Telemetry) -> ApiModel:
        with self.lock:
            self.staged = {key: value for key, value in self.staged.items() if value.valid_until > now}
            match operation, request:
                case ("media/capabilities" | "media/playback/capabilities", play.PlaybackTarget()):
                    if not connected(request, telemetry, now):
                        raise unconfirmed()
                    return play.PlaybackContract(
                        **reply(request).model_dump(),
                        media_version="shenban-device-playback-v1",
                        audio_mime="audio/wav",
                        max_chunk_bytes=play.MAX_CHUNK_BYTES,
                        ordered_commands=True,
                        stop_on_disconnect=True,
                    )
                case ("media/playback/stage", play.StageAudio()):
                    return self.stage(request, now, telemetry)
                case ("media/playback/command", play.PlaybackCommand()):
                    return self.playback_command(request, now, telemetry)
                case ("media/playback/status", play.ReadPlayback()):
                    return self.playback_status(request, now, telemetry)
                case ("media/verify" | "media/playback/verify", MediaReceiptQuery()):
                    return self.verify(request, now)
                case ("media/recording/capabilities", record.RecordingProbe()):
                    return self.recording_capabilities(request, now, telemetry)
                case ("media/recording/start", record.BeginRecording()):
                    return self.start_capture(request, now, telemetry)
                case ("media/recording/stop", record.EndRecording()):
                    return self.stop_capture(request, now, telemetry)
                case ("media/recording/status", record.RecordingCommand()):
                    return self.recording_status(request, now, telemetry)
                case ("media/recording/chunk", record.WavChunkRequest()):
                    return self.recording_chunk(request, now)
        raise unavailable()

    def playback_for(self, request: play.PlaybackTarget) -> Playback:
        run = self.playbacks.setdefault(request.playback_id, Playback(scope(request)))
        if run.scope != scope(request):
            raise mismatch()
        return run

    def stage(self, request: play.StageAudio, now: datetime, telemetry: Telemetry) -> play.StagedAudio:
        if request.valid_until <= now or not connected(request, telemetry, now):
            raise unconfirmed()
        try:
            chunk = b64decode(request.body_base64, validate=True)
        except Base64Error:
            raise ProductError(422, "VALIDATION_FAILED", "播报片段编码无效。") from None
        end = request.offset + len(chunk)
        if not chunk or end > request.byte_size or request.byte_size > MAX_WAVE_BYTES:
            raise ProductError(422, "VALIDATION_FAILED", "播报片段大小或偏移无效。")

        run = self.playback_for(request)
        current = self.staged.get(request.playback_id)
        identity = request.sha256, request.byte_size, request.expected_device_revision, request.valid_until
        if current is None:
            if run.sequence or request.offset != 0:
                raise unconfirmed()
            current = Staging(*identity)
            self.staged[request.playback_id] = current
        elif identity != (current.sha256, current.byte_size, current.device_revision, current.valid_until):
            raise mismatch()

        if request.offset in current.lengths:
            if current.lengths[request.offset] != len(chunk) or current.data[request.offset : end] != chunk:
                raise mismatch()
        else:
            if request.offset != len(current.data) or run.sequence:
                raise unconfirmed()
            if end == current.byte_size:
                digest = sha256(current.data)
                digest.update(chunk)
                if digest.hexdigest() != current.sha256:
                    raise ProductError(422, "CHECKSUM_MISMATCH", "播报内容与原音频摘要不一致。")
            current.data.extend(chunk)
            current.lengths[request.offset] = len(chunk)
        return play.StagedAudio(
            **reply(request).model_dump(),
            playback_id=request.playback_id,
            sha256=request.sha256,
            offset=request.offset,
            stored_bytes=len(chunk),
            stored=True,
        )

    def submit_playback(
        self, run: Playback, request: play.PlaybackCommand, now: datetime, telemetry: Telemetry
    ) -> RemoteJob:
        staged = self.staged.get(request.playback_id)
        if (
            staged is None
            or not connected(request, telemetry, now)
            or (request.sha256, request.byte_size, request.expected_device_revision)
            != (staged.sha256, staged.byte_size, staged.device_revision)
            or len(staged.data) != staged.byte_size
        ):
            raise ProductError(409, "STATE_TRANSITION_INVALID", "原播报音频暂存尚未通过核验。")
        expiry = min(staged.valid_until, request.valid_until)
        pcm, rate, span = playback_pcm(staged.data)
        run.start, run.issued_at, run.duration_ms = request.model_copy(update={"valid_until": expiry}), now, span
        return self.remote.start_remote(
            request.command_id, "play_audio", span, expires_at=expiry, audio_pcm=pcm, sample_rate=rate
        )

    def playback_command(
        self, request: play.PlaybackCommand, now: datetime, telemetry: Telemetry
    ) -> play.PlaybackResult:
        run = self.playback_for(request)
        order = self.orders.get(request.command_id)
        if order is not None:
            if order.request != request:
                raise mismatch()
            return self.playback_result(request, run, order, self.read_playback_job(run), now, telemetry)

        if request.action == "stop" and run.start is not None:
            start = run.start
            if (
                (request.confirmed_revision, request.voice_id, request.voice_version)
                != (start.confirmed_revision, start.voice_id, start.voice_version)
                or request.sha256 not in (None, start.sha256)
                or request.byte_size not in (None, start.byte_size)
            ):
                raise mismatch()
        order = PlaybackOrder(request)
        self.orders[request.command_id] = order
        previous_sequence = run.sequence
        run.sequence = max(previous_sequence, request.sequence)
        job = None
        if request.action in ("pause", "resume") or request.valid_until <= now or request.sequence <= previous_sequence:
            order.rejected = True
        elif request.action == "start":
            if previous_sequence or request.sequence != 1:
                order.rejected = True
            else:
                try:
                    job = self.submit_playback(run, request, now, telemetry)
                except ProductError as error:
                    if error.code in REJECTIONS or error.code == "IDEMPOTENCY_MISMATCH":
                        run.start = None
                        order.rejected = True
                    if error.code not in REJECTIONS:
                        raise
        elif run.start is not None:
            job = self.remote.stop_remote(run.start.command_id)
        return self.playback_result(request, run, order, job, now, telemetry)

    def read_playback_job(self, run: Playback) -> RemoteJob | None:
        return self.remote.read_remote(run.start.command_id) if run.start is not None else None

    def playback_status(self, request: play.ReadPlayback, now: datetime, telemetry: Telemetry) -> play.PlaybackResult:
        run = self.playbacks.get(request.playback_id)
        order = self.orders.get(request.command_id)
        if (
            run is None
            or run.scope != scope(request)
            or order is None
            or (order.request.playback_id, order.request.sequence) != (request.playback_id, request.sequence)
        ):
            return self.playback_result(request, None, None, None, now, telemetry)
        return self.playback_result(request, run, order, self.read_playback_job(run), now, telemetry)

    def playback_result(
        self,
        request: play.PlaybackCommand | play.ReadPlayback,
        run: Playback | None,
        order: PlaybackOrder | None,
        job: RemoteJob | None,
        now: datetime,
        telemetry: Telemetry,
    ) -> play.PlaybackResult:
        delivery: PlaybackDelivery = "unknown"
        events: tuple[MediaReceiptInput, ...] = ()
        if order is not None and order.rejected:
            delivery = "rejected"
        elif run is not None and order is not None:
            if job is not None and run.start is not None and job.id == run.start.command_id:
                self.observe_playback(run, run.start, job, now)
                if job.status == "cancelled" and job.started_at is None and order.request.action == "start":
                    delivery = "rejected"
                elif job.status in ("queued", "running", "stopping") and telemetry.connection == "connected":
                    delivery = "accepted" if run.events and order.request.action == "start" else "pending"
            events = tuple(event for event, _ in run.events)
            if events and events[-1].event_type != "started":
                delivery = "accepted"
            if isinstance(request, play.ReadPlayback) and request.after_event_id is not None:
                for index, event in enumerate(events):
                    if event.event_id == request.after_event_id:
                        events = events[index + 1 :]
                        break
        return play.PlaybackResult(
            **reply(request).model_dump(),
            playback_id=request.playback_id,
            command_id=request.command_id,
            sequence=request.sequence,
            connection=telemetry.connection,
            delivery=delivery,
            definitely_not_applied=delivery == "rejected",
            events=events,
        )

    @staticmethod
    def observe_playback(run: Playback, start: play.PlaybackCommand, job: RemoteJob, now: datetime) -> None:
        issued_at = run.issued_at
        if issued_at is None or (run.events and run.events[-1][0].event_type != "started"):
            return
        started_at = job.started_at
        if not run.events and started_at is not None and issued_at <= started_at <= min(now, start.valid_until):
            AtomMedia.add_playback_event(run, start, "started", 0, started_at)
        finished_at = job.finished_at
        if finished_at is None or not (run.events[-1][1] if run.events else issued_at) <= finished_at <= now:
            return
        if job.status == "completed" and run.events:
            AtomMedia.add_playback_event(run, start, "ended", run.duration_ms, finished_at)
        elif job.status in ("stopped", "failed"):
            AtomMedia.add_playback_event(run, start, job.status, 0, finished_at)

    @staticmethod
    def add_playback_event(
        run: Playback, start: play.PlaybackCommand, event: PlaybackEvent, position_ms: int, observed_at: datetime
    ) -> None:
        event_id = uuid5(start.command_id, f"shenban-atom-playback:{event}")
        receipt = MediaReceiptInput(
            resource_id=start.playback_id,
            event_id=event_id,
            event_type=event,
            position_ms=position_ms,
            receipt_ref=str(event_id),
        )
        run.events.append((receipt, observed_at))

    def verify(self, request: MediaReceiptQuery, now: datetime) -> DeviceMediaConfirmation:
        run = self.playbacks.get(request.event.resource_id)
        if run is not None and run.scope[0] == address(request):
            for event, observed_at in run.events:
                if event == request.event and observed_at <= now:
                    return DeviceMediaConfirmation(**request.model_dump(), confirmed=True, observed_at=observed_at)
        return DeviceMediaConfirmation(**request.model_dump(), confirmed=False, observed_at=now)

    @staticmethod
    def recording_capabilities(
        request: record.RecordingProbe, now: datetime, telemetry: Telemetry
    ) -> record.RecordingContract:
        if not connected(request, telemetry, now) or request.firmware_version_id != telemetry.firmware_version_id:
            raise unconfirmed()
        return record.RecordingContract(
            **reply(request).model_dump(),
            media_version=request.media_version,
            binding_revision=request.binding_revision,
            device_revision=telemetry.device_revision,
            firmware_version_id=request.firmware_version_id,
            observed_at=telemetry.observed_at,
            max_capture_ms=MAX_CAPTURE_MS,
            max_chunk_bytes=record.MAX_CHUNK_BYTES,
            audio_mime="audio/wav",
            deadline_enforced_by_device=True,
            stops_on_disconnect=True,
            exclusive_media=True,
            ordered_commands=True,
            upload_on_request_only=True,
        )

    def capture_for(self, request: record.RecordingTarget, capture_id: UUID) -> Capture:
        capture = self.captures.setdefault(capture_id, Capture(scope(request), request.expected_device_revision))
        if (capture.scope, capture.device_revision) != (scope(request), request.expected_device_revision):
            raise mismatch()
        return capture

    def start_capture(
        self, request: record.BeginRecording, now: datetime, telemetry: Telemetry
    ) -> record.RecordingObservation:
        capture = self.capture_for(request, request.capture_id)
        if capture.begin is not None:
            if capture.begin != request:
                raise mismatch()
            return self.recording_status(request, now, telemetry)
        capture.begin, capture.issued_at = request, now
        expiry = min(request.start_valid_until, request.capture_deadline, request.audio_valid_until)
        capture.duration_ms = min(MAX_CAPTURE_MS, request.max_capture_ms, int((expiry - now).total_seconds() * 1000))
        job = None
        if capture.end is not None or capture.duration_ms < MIN_DURATION_MS or not connected(request, telemetry, now):
            capture.start_rejected = True
        else:
            try:
                job = self.remote.start_remote(
                    request.capture_id,
                    "record",
                    capture.duration_ms,
                    expires_at=expiry,
                    sample_rate=RECORD_RATE,
                    retain_local=True,
                )
            except ProductError as error:
                if error.code in REJECTIONS or error.code == "IDEMPOTENCY_MISMATCH":
                    capture.start_rejected = True
                if error.code not in REJECTIONS:
                    raise
        return self.capture_result(request, capture, job, now, telemetry)

    def stop_capture(
        self, request: record.EndRecording, now: datetime, telemetry: Telemetry
    ) -> record.RecordingObservation:
        capture = self.capture_for(request, request.capture_id)
        if capture.end is None:
            capture.end, capture.stop_at = request, now
        elif capture.end != request:
            raise mismatch()
        if capture.begin is None or capture.start_rejected or request.sequence in capture.observations:
            return self.recording_status(request, now, telemetry)
        job = self.remote.stop_remote(request.capture_id, keep_pcm=not request.discard)
        return self.capture_result(request, capture, job, now, telemetry)

    def recording_status(
        self, request: record.RecordingCommand, now: datetime, telemetry: Telemetry
    ) -> record.RecordingObservation:
        capture = self.captures.get(request.capture_id)
        if capture is None:
            return self.recording_reply(request, now, telemetry)
        capture = self.capture_for(request, request.capture_id)
        original = capture.begin if request.sequence == 1 else capture.end
        if original is None:
            return self.recording_reply(request, now, telemetry)
        if (original.command_id, original.action) != (request.command_id, request.action):
            raise mismatch()
        observed = capture.observations.get(request.sequence)
        if (
            observed is not None
            and observed.state == "stopped"
            and not (observed.audio is not None and capture.end and capture.end.discard)
        ):
            return observed
        job = None
        if capture.begin is not None and not capture.start_rejected:
            job = self.remote.read_remote(request.capture_id)
        return self.capture_result(request, capture, job, now, telemetry)

    def capture_result(
        self,
        request: record.RecordingCommand,
        capture: Capture,
        job: RemoteJob | None,
        now: datetime,
        telemetry: Telemetry,
    ) -> record.RecordingObservation:
        if request.sequence == 1 and capture.start_rejected:
            return self.recording_reply(request, now, telemetry, "rejected", definitely_not_started=True)
        if job is None or job.id != request.capture_id:
            return self.recording_reply(request, now, telemetry)
        if job.status == "cancelled" and job.started_at is None:
            return self.recording_reply(
                request, now, telemetry, "rejected", definitely_not_started=request.sequence == 1
            )
        if job.status == "failed":
            return self.recording_reply(request, now, telemetry, "rejected")

        begin, issued_at = capture.begin, capture.issued_at
        if begin is None or issued_at is None:
            return self.recording_reply(request, now, telemetry)
        if job.status in ("completed", "stopped"):
            finished_at = job.finished_at
            if finished_at is not None and max(issued_at, job.started_at or issued_at) <= finished_at <= now:
                return self.stopped_capture(request, capture, begin, job, finished_at, now, telemetry)
        if job.status == "running" and request.sequence == 1 and capture.end is None:
            observed_at = job.started_at
            if (
                observed_at is not None
                and issued_at <= observed_at <= min(now, begin.start_valid_until)
                and now < begin.capture_deadline
                and telemetry.connection == "connected"
            ):
                return self.capture_receipt(request, capture, observed_at, telemetry, "recording")
        if job.status in ("queued", "running", "stopping") and telemetry.connection == "connected":
            return self.recording_reply(request, now, telemetry, "pending")
        return self.recording_reply(request, now, telemetry)

    def stopped_capture(
        self,
        request: record.RecordingCommand,
        capture: Capture,
        begin: record.BeginRecording,
        job: RemoteJob,
        finished_at: datetime,
        now: datetime,
        telemetry: Telemetry,
    ) -> record.RecordingObservation:
        end = capture.end
        audio = None
        if end is not None and end.discard:
            if job.status == "completed" or job.pcm_size is not None or job.wav_digest is not None:
                discarded = self.discard_cache(end, capture, now)
                if discarded is None or discarded.id != end.command_id:
                    return self.recording_reply(request, now, telemetry)
                if discarded.status in ("queued", "running", "stopping"):
                    return self.recording_reply(request, now, telemetry, "pending")
                if discarded.status in ("failed", "cancelled", "stopped"):
                    return self.recording_reply(request, now, telemetry, "rejected")
                if (
                    discarded.status != "completed"
                    or discarded.finished_at is None
                    or capture.stop_at is None
                    or not capture.stop_at <= discarded.finished_at <= now
                ):
                    return self.recording_reply(request, now, telemetry)
                finished_at = max(finished_at, discarded.finished_at)
        else:
            expiry = min(begin.audio_valid_until, finished_at + CACHE_WINDOW)
            audio = self.capture_manifest(job, capture.duration_ms, finished_at, expiry)
        observed_at = max(finished_at, capture.stop_at) if request.sequence == 2 and capture.stop_at else finished_at
        return self.capture_receipt(request, capture, observed_at, telemetry, "stopped", audio=audio)

    def discard_cache(self, end: record.EndRecording, capture: Capture, now: datetime) -> RemoteJob | None:
        existing = self.remote.read_remote(end.command_id)
        if existing is not None or capture.discard_queued or capture.stop_at is None:
            return existing
        expiry = capture.stop_at + CACHE_WINDOW
        if expiry <= now:
            return None
        try:
            job = self.remote.start_remote(end.command_id, "discard", 0, expires_at=expiry, source_id=end.capture_id)
        except ProductError as error:
            if error.code not in REJECTIONS:
                raise
            return None
        capture.discard_queued = True
        return job

    @staticmethod
    def capture_manifest(
        job: RemoteJob, max_duration_ms: int, finished_at: datetime, expiry: datetime
    ) -> record.WavManifest | None:
        size, digest = job.pcm_size, job.wav_digest
        if (
            size is None
            or size % 2
            or not MIN_DURATION_MS * PCM_BYTES_PER_MILLISECOND <= size <= max_duration_ms * PCM_BYTES_PER_MILLISECOND
            or digest is None
            or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
            or expiry <= finished_at
        ):
            return None
        return record.WavManifest(
            mime="audio/wav",
            byte_size=PCM_HEADER_BYTES + size,
            duration_ms=duration_ms(size // 2),
            sha256=digest,
            expires_at=expiry,
        )

    def capture_receipt(
        self,
        request: record.RecordingCommand,
        capture: Capture,
        observed_at: datetime,
        telemetry: Telemetry,
        state: Literal["recording", "stopped"],
        *,
        audio: record.WavManifest | None = None,
    ) -> record.RecordingObservation:
        previous = capture.observations.get(request.sequence)
        if previous is not None and previous.state == state and previous.audio == audio:
            return previous
        evidence = uuid5(request.command_id, f"shenban-atom-recording:{request.capture_id}:{state}:{audio is not None}")
        result = self.recording_reply(request, observed_at, telemetry, state, receipt_id=evidence, audio=audio)
        capture.observations[request.sequence] = result
        return result

    @staticmethod
    def recording_reply(
        request: record.RecordingCommand,
        observed_at: datetime,
        telemetry: Telemetry,
        state: RecordingState = "unknown",
        *,
        receipt_id: UUID | None = None,
        definitely_not_started: bool = False,
        audio: record.WavManifest | None = None,
    ) -> record.RecordingObservation:
        return record.RecordingObservation(
            **reply(request).model_dump(),
            media_version=request.media_version,
            binding_revision=request.binding_revision,
            device_revision=telemetry.device_revision,
            capture_id=request.capture_id,
            command_id=request.command_id,
            sequence=request.sequence,
            connection=telemetry.connection,
            state=state,
            observed_at=observed_at,
            receipt_id=receipt_id,
            physical_receipt=receipt_id is not None,
            definitely_not_started=definitely_not_started,
            audio=audio,
        )

    def recording_chunk(self, request: record.WavChunkRequest, now: datetime) -> record.WavChunk:
        capture = self.captures.get(request.capture_id)
        if capture is None or (capture.end is not None and capture.end.discard):
            raise unconfirmed()
        capture = self.capture_for(request, request.capture_id)
        manifest = next(
            (
                receipt.audio
                for receipt in capture.observations.values()
                if receipt.receipt_id == request.stopped_receipt_id
            ),
            None,
        )
        end = request.offset + request.length
        if manifest is None or manifest.sha256 != request.sha256 or end > manifest.byte_size:
            raise unconfirmed()
        if manifest.expires_at <= now:
            raise ProductError(410, "RESOURCE_EXPIRED", "板端录音已超过临时留存期限。")

        upload_id = uuid5(request.capture_id, "shenban-atom-recording:upload")
        job: RemoteJob | None
        if capture.upload_at is None:
            job = self.remote.start_remote(
                upload_id, "upload", 0, expires_at=manifest.expires_at, source_id=request.capture_id
            )
            capture.upload_at = now
        else:
            job = self.remote.read_remote(upload_id)
        if job is None or job.id != upload_id:
            raise unconfirmed()
        if job.status in ("failed", "cancelled", "stopped"):
            raise ProductError(409, "DEVICE_AUDIO_UNAVAILABLE", "设备未能上传原录音。")
        if (
            job.status != "completed"
            or job.finished_at is None
            or not capture.upload_at <= job.finished_at <= min(now, manifest.expires_at)
        ):
            raise unconfirmed()
        pcm = job.pcm
        if pcm is None:
            source = self.remote.read_remote(request.capture_id)
            pcm = source.pcm if source is not None and source.id == request.capture_id else None
        if pcm is None or len(pcm) + PCM_HEADER_BYTES != manifest.byte_size:
            raise unconfirmed()
        payload = canonical_header(len(pcm) // 2) + pcm
        if sha256(payload).hexdigest() != manifest.sha256:
            raise ProductError(422, "CHECKSUM_MISMATCH", "上传音频与板端录音摘要不一致。")
        return record.WavChunk(
            **reply(request).model_dump(),
            media_version=request.media_version,
            binding_revision=request.binding_revision,
            capture_id=request.capture_id,
            stopped_receipt_id=request.stopped_receipt_id,
            sha256=request.sha256,
            offset=request.offset,
            body_base64=b64encode(payload[request.offset : end]).decode("ascii"),
        )
