import io
import wave
from base64 import b64decode, b64encode
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from unittest import TestCase
from uuid import UUID, uuid4

from shenban.product.devices.atom_lab import AtomLab
from shenban.product.devices.atom_lab.media import AtomMedia
from shenban.product.devices.atom_lab.remote import PROTOCOL, RemoteAction, RemoteJob
from shenban.product.devices.bindings import DeviceMediaConfirmation, MediaReceiptQuery
from shenban.product.devices.media import playback as play
from shenban.product.devices.media.recording_contract import (
    BeginRecording,
    EndRecording,
    RecordingCommand,
    RecordingContract,
    RecordingObservation,
    RecordingProbe,
    RecordingTarget,
    WavChunk,
    WavChunkRequest,
)
from shenban.product.devices.models import Telemetry
from shenban.product.errors import ApiModel, ProductError


class QueueStub:
    def __init__(self) -> None:
        self.jobs: dict[UUID, RemoteJob] = {}
        self.starts: list[RemoteJob] = []
        self.stops: list[tuple[UUID, bool]] = []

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
        job = RemoteJob(command_id, action, duration_ms, expires_at, sample_rate, retain_local, source_id, audio_pcm)
        self.starts.append(job)
        self.jobs[command_id] = job
        return job

    def stop_remote(self, command_id: UUID, *, keep_pcm: bool = False) -> RemoteJob | None:
        self.stops.append((command_id, keep_pcm))
        job = self.jobs.get(command_id)
        if job is not None and job.status == "running":
            job = replace(job, status="stopping")
            self.jobs[command_id] = job
        return job

    def read_remote(self, command_id: UUID) -> RemoteJob | None:
        return self.jobs.get(command_id)


def wav(pcm: bytes, rate: int) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(pcm)
    return output.getvalue()


class AtomMediaTests(TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 4, 8, tzinfo=UTC)
        self.queue = QueueStub()
        self.media = AtomMedia(self.queue)
        self.telemetry = Telemetry(
            observed_at=self.now,
            connection="connected",
            device_revision=2,
            battery_percent=None,
            signal_dbm=None,
            volume=None,
            noise=None,
            latency=None,
            firmware_version_id="atom-test",
        )
        self.target = RecordingTarget(
            binding_id=uuid4(),
            device_id=uuid4(),
            protocol_version="shenban-atom-workflow-v2",
            adapter_ref="atom-test",
            binding_revision=3,
            expected_device_revision=2,
        )

    def call[T: ApiModel](self, operation: str, request: ApiModel, reply: type[T]) -> T:
        result = self.media.call(operation, request, self.now, self.telemetry)
        assert isinstance(result, reply)
        return result

    def advance(self, milliseconds: int) -> None:
        self.now += timedelta(milliseconds=milliseconds)
        self.telemetry = self.telemetry.model_copy(update={"observed_at": self.now})

    def recording(self) -> tuple[BeginRecording, EndRecording, RecordingCommand]:
        start = BeginRecording(
            **self.target.model_dump(),
            capture_id=uuid4(),
            command_id=uuid4(),
            start_valid_until=self.now + timedelta(seconds=2),
            capture_deadline=self.now + timedelta(seconds=2),
            audio_valid_until=self.now + timedelta(seconds=15),
            max_capture_ms=2000,
        )
        stop = EndRecording(**self.target.model_dump(), capture_id=start.capture_id, command_id=uuid4(), discard=False)
        return start, stop, RecordingCommand.model_validate(stop.model_dump(exclude={"discard"}))

    def stage_playback(self, payload: bytes) -> tuple[play.PlaybackCommand, play.StageAudio]:
        target = play.PlaybackTarget(**self.target.model_dump(exclude={"media_version"}), playback_id=uuid4())
        for operation in ("media/capabilities", "media/playback/capabilities"):
            result = self.call(operation, target, play.PlaybackContract)
            self.assertTrue(result.matches(target))
        command = play.PlaybackCommand(
            **target.model_dump(),
            command_id=uuid4(),
            sequence=1,
            action="start",
            valid_until=self.now + timedelta(seconds=6),
            confirmed_revision=2,
            voice_id=uuid4(),
            voice_version=uuid4(),
            sha256=sha256(payload).hexdigest(),
            byte_size=len(payload),
        )
        assert command.sha256 is not None
        assert command.byte_size is not None
        offset = len(payload) // 2
        first = play.StageAudio(
            **target.model_dump(),
            sha256=command.sha256,
            byte_size=command.byte_size,
            offset=0,
            valid_until=command.valid_until,
            body_base64=b64encode(payload[:offset]).decode("ascii"),
        )
        last = first.model_copy(update={"offset": offset, "body_base64": b64encode(payload[offset:]).decode("ascii")})
        for chunk in (first, first, last):
            staged = self.call("media/playback/stage", chunk, play.StagedAudio)
            self.assertTrue(staged.stored)
            self.assertEqual((staged.offset, staged.sha256), (chunk.offset, command.sha256))
        return command, last

    def test_playback_delivers_unmodified_supported_pcm_and_verifiable_hardware_events(self) -> None:
        pcm = b"\x03\x10\xfd\xef" * 120
        command, staged = self.stage_playback(wav(pcm, 24_000))
        original = self.call("media/playback/command", command, play.PlaybackResult)
        self.assertEqual((original.delivery, original.sequence, original.events), ("pending", 1, ()))
        self.assertEqual(self.call("media/playback/command", command, play.PlaybackResult), original)
        self.assertEqual(len(self.queue.starts), 1)
        job = self.queue.starts[0]
        self.assertEqual(
            (job.id, job.action, job.duration_ms, job.sample_rate), (command.command_id, "play_audio", 10, 24000)
        )
        self.assertEqual(job.playback_pcm, pcm)
        self.assertTrue(self.call("media/playback/stage", staged, play.StagedAudio).stored)

        read = play.ReadPlayback.model_validate(
            command.model_dump(
                exclude={
                    "action",
                    "valid_until",
                    "confirmed_revision",
                    "voice_id",
                    "voice_version",
                    "sha256",
                    "byte_size",
                }
            )
        )
        self.queue.jobs[job.id] = replace(job, status="running")
        self.assertFalse(self.call("media/playback/status", read, play.PlaybackResult).events)
        self.advance(250)
        started_at = self.now
        self.queue.jobs[job.id] = replace(job, status="running", started_at=started_at)
        (started,) = self.call("media/playback/status", read, play.PlaybackResult).events
        self.assertEqual((started.event_type, started.position_ms), ("started", 0))
        self.advance(50)
        self.queue.jobs[job.id] = replace(job, status="completed", started_at=started_at, finished_at=self.now)
        result = self.call("media/playback/status", read, play.PlaybackResult)
        self.assertEqual([event.event_type for event in result.events], ["started", "ended"])
        ended = result.events[1]
        self.assertEqual(ended.position_ms, 10)
        after_start = read.model_copy(update={"after_event_id": started.event_id})
        self.assertEqual(self.call("media/playback/status", after_start, play.PlaybackResult).events, (ended,))

        evidence = MediaReceiptQuery(
            **self.target.model_dump(include={"binding_id", "device_id", "protocol_version", "adapter_ref"}),
            event=started,
        )
        verified = self.call("media/verify", evidence, DeviceMediaConfirmation)
        self.assertTrue(verified.confirmed)
        self.assertEqual(verified.observed_at, started_at)
        changed = evidence.model_copy(update={"event": started.model_copy(update={"position_ms": 1})})
        self.assertFalse(self.call("media/playback/verify", changed, DeviceMediaConfirmation).confirmed)

    def test_playback_resamples_rendered_wav_and_waits_for_stop(self) -> None:
        command, _ = self.stage_playback(wav(b"\x23\x01" * 441, 22_050))
        self.call("media/playback/command", command, play.PlaybackResult)
        job = self.queue.jobs[command.command_id]
        self.assertEqual((job.duration_ms, job.sample_rate, job.playback_pcm), (20, 24000, b"\x23\x01" * 480))
        self.advance(200)
        self.queue.jobs[job.id] = replace(job, status="running", started_at=self.now)
        pause = command.model_copy(update={"action": "pause", "sequence": 2, "command_id": uuid4()})
        rejected = self.call("media/playback/command", pause, play.PlaybackResult)
        self.assertEqual((rejected.delivery, rejected.definitely_not_applied, rejected.events), ("rejected", True, ()))
        self.assertEqual(self.queue.stops, [])
        stop = command.model_copy(update={"action": "stop", "sequence": 3, "command_id": uuid4()})
        requested = self.call("media/playback/command", stop, play.PlaybackResult)
        self.assertEqual(
            (requested.command_id, requested.sequence, requested.delivery), (stop.command_id, 3, "pending")
        )
        self.assertEqual([event.event_type for event in requested.events], ["started"])
        self.assertEqual(self.queue.stops, [(job.id, False)])

        self.advance(500)
        self.queue.jobs[job.id] = replace(self.queue.jobs[job.id], status="stopped", finished_at=self.now)
        result = self.call("media/playback/command", stop, play.PlaybackResult)
        self.assertEqual((result.command_id, result.sequence, result.delivery), (stop.command_id, 3, "accepted"))
        self.assertEqual([event.event_type for event in result.events], ["started", "stopped"])
        self.assertEqual(self.queue.stops, [(job.id, False)])

    def test_playback_rejects_conflicting_bytes_and_non_pcm(self) -> None:
        command, staged = self.stage_playback(b"This is not a WAV file.")
        with self.assertRaises(ProductError) as conflict:
            changed = staged.model_copy(update={"body_base64": b64encode(b"123456789012").decode("ascii")})
            self.call("media/playback/stage", changed, play.StagedAudio)
        self.assertEqual(conflict.exception.code, "IDEMPOTENCY_MISMATCH")
        result = self.call("media/playback/command", command, play.PlaybackResult)
        self.assertEqual((result.delivery, result.definitely_not_applied, result.events), ("rejected", True, ()))
        self.assertEqual(self.queue.starts, [])

    def test_recording_requires_microphone_and_stop_evidence(self) -> None:
        start, stop, read_stop = self.recording()
        capture = start.capture_id
        result = self.call("media/recording/start", start, RecordingObservation)
        self.assertEqual((result.command_id, result.sequence, result.state), (start.command_id, 1, "pending"))
        self.assertFalse(result.physical_receipt)
        self.assertEqual(
            [(job.id, job.action, job.retain_local) for job in self.queue.starts], [(capture, "record", True)]
        )
        self.assertEqual(self.call("media/recording/start", start, RecordingObservation), result)
        self.assertEqual(len(self.queue.starts), 1)

        self.advance(100)
        self.queue.jobs[capture] = replace(self.queue.jobs[capture], status="running")
        read_start = RecordingCommand.model_validate(
            self.target.model_dump()
            | {"capture_id": capture, "command_id": start.command_id, "sequence": 1, "action": "start"}
        )
        self.assertEqual(self.call("media/recording/status", read_start, RecordingObservation).state, "pending")
        self.advance(100)
        self.queue.jobs[capture] = replace(self.queue.jobs[capture], started_at=self.now)
        active = self.call("media/recording/status", read_start, RecordingObservation)
        self.assertEqual((active.state, active.observed_at, active.physical_receipt), ("recording", self.now, True))

        self.advance(500)
        stopping = self.call("media/recording/stop", stop, RecordingObservation)
        self.assertEqual((stopping.command_id, stopping.sequence, stopping.state), (stop.command_id, 2, "pending"))
        self.assertEqual(self.queue.stops, [(capture, True)])
        self.assertFalse(stopping.physical_receipt)

        self.advance(50)
        pcm = b"\x01\x02" * 8000
        payload = wav(pcm, 16_000)
        self.queue.jobs[capture] = replace(
            self.queue.jobs[capture],
            status="stopped",
            finished_at=self.now,
            pcm_size=len(pcm),
            wav_digest=sha256(payload).hexdigest(),
        )
        stopped = self.call("media/recording/status", read_stop, RecordingObservation)
        self.assertEqual((stopped.command_id, stopped.sequence, stopped.state), (stop.command_id, 2, "stopped"))
        self.assertTrue(stopped.physical_receipt)
        self.assertIsNotNone(stopped.receipt_id)
        assert stopped.audio is not None
        self.assertEqual((stopped.audio.byte_size, stopped.audio.duration_ms), (16044, 500))
        self.assertEqual(stopped.audio.sha256, sha256(payload).hexdigest())
        self.advance(50)
        self.assertEqual(self.call("media/recording/status", read_stop, RecordingObservation), stopped)
        self.assertEqual([job.action for job in self.queue.starts], ["record"])

    def test_recording_upload_requires_original_receipt_range_and_explicit_request(self) -> None:
        probe = RecordingProbe(**self.target.model_dump(), firmware_version_id="atom-test")
        self.assertTrue(self.call("media/recording/capabilities", probe, RecordingContract).upload_on_request_only)
        start, _, _ = self.recording()
        start = start.model_copy(
            update={
                "capture_deadline": self.now + timedelta(seconds=4),
                "start_valid_until": self.now + timedelta(seconds=4),
                "max_capture_ms": 4000,
            }
        )
        self.call("media/recording/start", start, RecordingObservation)
        pcm = b"\x26\x03" * 56000
        payload = wav(pcm, 16_000)
        digest = sha256(payload).hexdigest()
        self.advance(3500)
        job = self.queue.jobs[start.capture_id]
        self.queue.jobs[job.id] = replace(
            job, status="completed", finished_at=self.now, pcm_size=len(pcm), wav_digest=digest
        )
        stopped = self.call("media/recording/start", start, RecordingObservation)
        self.assertEqual(stopped.state, "stopped")
        assert stopped.receipt_id is not None
        assert stopped.audio is not None
        self.assertEqual(stopped.audio.expires_at, start.audio_valid_until)
        body = WavChunkRequest(
            **self.target.model_dump(),
            capture_id=job.id,
            stopped_receipt_id=stopped.receipt_id,
            sha256=digest,
            offset=0,
            length=98304,
        )
        for bad in (
            body.model_copy(update={"stopped_receipt_id": uuid4()}),
            body.model_copy(update={"sha256": "0" * 64}),
            body.model_copy(update={"offset": len(payload)}),
        ):
            with self.assertRaises(ProductError):
                self.call("media/recording/chunk", bad, WavChunk)
        self.assertEqual([entry.action for entry in self.queue.starts], ["record"])

        for _ in range(2):
            with self.assertRaises(ProductError) as waiting:
                self.call("media/recording/chunk", body, WavChunk)
            self.assertTrue(waiting.exception.retryable)
        self.assertEqual([entry.action for entry in self.queue.starts], ["record", "upload"])
        upload = self.queue.starts[1]
        self.assertEqual(upload.source_id, job.id)
        self.assertIsNone(upload.playback_pcm)
        self.advance(250)
        self.queue.jobs[upload.id] = replace(upload, status="completed", finished_at=self.now)
        self.queue.jobs[job.id] = replace(self.queue.jobs[job.id], pcm=b"\x01" * len(pcm))
        with self.assertRaises(ProductError) as corrupted:
            self.call("media/recording/chunk", body, WavChunk)
        self.assertEqual(corrupted.exception.code, "CHECKSUM_MISMATCH")
        self.queue.jobs[job.id] = replace(self.queue.jobs[job.id], pcm=pcm)
        head = self.call("media/recording/chunk", body, WavChunk)
        tail_request = body.model_copy(update={"offset": body.length, "length": len(payload) - body.length})
        tail = self.call("media/recording/chunk", tail_request, WavChunk)
        self.assertEqual(b64decode(head.body_base64) + b64decode(tail.body_base64), payload)
        self.assertEqual(self.call("media/recording/chunk", tail_request, WavChunk), tail)
        self.assertEqual(len(self.queue.starts), 2)

    def test_discard_waits_for_board_cache_clearance_after_natural_stop(self) -> None:
        start, stop, read_stop = self.recording()
        stop = stop.model_copy(update={"discard": True})
        self.call("media/recording/start", start, RecordingObservation)
        job = self.queue.jobs[start.capture_id]
        self.advance(400)
        pcm = b"\x01\x01" * 6400
        self.queue.jobs[job.id] = replace(
            job,
            status="completed",
            finished_at=self.now,
            pcm_size=len(pcm),
            wav_digest=sha256(wav(pcm, 16_000)).hexdigest(),
        )
        waiting = self.call("media/recording/stop", stop, RecordingObservation)
        self.assertEqual((waiting.state, waiting.physical_receipt, waiting.audio), ("pending", False, None))
        self.assertEqual(self.queue.stops, [(job.id, False)])
        discard = self.queue.starts[1]
        self.assertEqual((discard.id, discard.action, discard.source_id), (stop.command_id, "discard", job.id))
        self.assertEqual(self.call("media/recording/status", read_stop, RecordingObservation), waiting)
        self.advance(250)
        self.queue.jobs[discard.id] = replace(discard, status="completed", finished_at=self.now)
        stopped = self.call("media/recording/status", read_stop, RecordingObservation)
        self.assertEqual((stopped.state, stopped.physical_receipt, stopped.audio), ("stopped", True, None))
        self.assertEqual((stopped.command_id, stopped.sequence), (stop.command_id, 2))
        self.queue.jobs.clear()
        self.assertEqual(self.call("media/recording/stop", stop, RecordingObservation), stopped)
        self.assertEqual(len(self.queue.starts), 2)

    def test_late_start_and_unconfirmed_stop_are_not_physical_receipts(self) -> None:
        start, stop, _ = self.recording()
        unknown = self.call("media/recording/stop", stop, RecordingObservation)
        self.assertEqual(
            (unknown.state, unknown.physical_receipt, unknown.command_id), ("unknown", False, stop.command_id)
        )
        rejected = self.call("media/recording/start", start, RecordingObservation)
        self.assertEqual(
            (rejected.state, rejected.definitely_not_started, rejected.physical_receipt), ("rejected", True, False)
        )
        self.assertEqual(self.queue.starts, [])

    def test_media_uses_original_capture_for_real_queue_stop_and_explicit_upload(self) -> None:
        lab = AtomLab(lambda: self.now)
        self.media = AtomMedia(lab)
        self.assertEqual(lab.poll(None, protocol_version=PROTOCOL).action, "idle")
        start, stop, read_stop = self.recording()
        self.call("media/recording/start", start, RecordingObservation)
        delivery = lab.poll(None, protocol_version=PROTOCOL)
        self.assertEqual(
            (delivery.command_id, delivery.action, delivery.retain_local), (start.capture_id, "record", True)
        )

        self.advance(150)
        lab.poll(start.capture_id, protocol_version=PROTOCOL, audio_active=True)
        self.assertEqual(self.call("media/recording/start", start, RecordingObservation).state, "recording")
        self.advance(300)
        self.assertEqual(self.call("media/recording/stop", stop, RecordingObservation).state, "pending")
        instruction = lab.poll(start.capture_id, protocol_version=PROTOCOL)
        self.assertEqual(
            (instruction.command_id, instruction.action, instruction.keep_pcm), (start.capture_id, "stop", True)
        )

        self.advance(50)
        pcm = b"\x15\x01" * 4800
        payload = wav(pcm, 16_000)
        digest = sha256(payload).hexdigest()
        lab.complete(start.capture_id, "stopped", b"", len(pcm), digest)
        result = self.call("media/recording/status", read_stop, RecordingObservation)
        self.assertEqual((result.state, result.sequence), ("stopped", 2))
        self.assertEqual(lab.poll(None, protocol_version=PROTOCOL).action, "idle")
        assert result.receipt_id is not None
        chunk = WavChunkRequest(
            **self.target.model_dump(),
            capture_id=start.capture_id,
            stopped_receipt_id=result.receipt_id,
            sha256=digest,
            offset=0,
            length=len(payload),
        )
        with self.assertRaises(ProductError):
            self.call("media/recording/chunk", chunk, WavChunk)
        upload = lab.poll(None, protocol_version=PROTOCOL)
        self.assertEqual((upload.action, upload.source_id), ("upload", start.capture_id))
        assert upload.command_id is not None
        self.advance(150)
        lab.complete(upload.command_id, "completed", pcm)
        self.assertEqual(b64decode(self.call("media/recording/chunk", chunk, WavChunk).body_base64), payload)
