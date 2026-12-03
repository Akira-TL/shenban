from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, model_validator

from shenban.product.devices.adapter import DeviceTarget
from shenban.product.devices.media.playback import DeviceReply
from shenban.product.devices.models import Connection, Digest, Opaque, Revision
from shenban.product.errors import ApiModel
from shenban.product.recordings.limits import MIN_DURATION_MS, STANDARD_DURATION_MS, pcm_size

MEDIA_VERSION = "shenban-device-recording-v1"
MediaVersion = Literal["shenban-device-recording-v1"]
MAX_CHUNK_BYTES = 96 * 1024
Duration = Annotated[StrictInt, Field(ge=MIN_DURATION_MS, le=STANDARD_DURATION_MS)]
ChunkSize = Annotated[StrictInt, Field(ge=1, le=MAX_CHUNK_BYTES)]
CaptureState = Literal["reserved", "starting", "recording", "stopping", "stopped", "unknown", "rejected", "cancelled"]
Action = Literal["start", "stop"]


class RecordingTarget(DeviceTarget):
    media_version: MediaVersion = MEDIA_VERSION
    binding_revision: Revision
    expected_device_revision: Revision


class RecordingProbe(RecordingTarget):
    firmware_version_id: Opaque


class RecordingContract(DeviceReply):
    media_version: MediaVersion
    binding_revision: Revision
    device_revision: Revision
    firmware_version_id: Opaque
    observed_at: AwareDatetime
    max_capture_ms: Duration
    max_chunk_bytes: ChunkSize | None
    audio_mime: Literal["audio/wav"] | None
    deadline_enforced_by_device: Literal[True]
    stops_on_disconnect: Literal[True]
    exclusive_media: Literal[True]
    ordered_commands: Literal[True]
    upload_on_request_only: Literal[True]

    @model_validator(mode="after")
    def coherent_audio(self) -> Self:
        if (self.audio_mime is None) != (self.max_chunk_bytes is None):
            raise ValueError("音频传输能力须同时声明格式和片段上限")
        return self


class CaptureCapability(ApiModel):
    child_id: UUID
    binding_id: UUID
    device_id: UUID
    binding_revision: Revision
    device_revision: Revision
    max_capture_ms: Duration
    audio_mime: Literal["audio/wav"] | None


class ReserveCapture(ApiModel):
    capture_id: UUID
    expected_binding_revision: Revision
    expected_device_revision: Revision


class StartCapture(ApiModel):
    command_id: UUID
    expected_revision: Revision


class StopCapture(ApiModel):
    command_id: UUID
    expected_binding_revision: Revision
    discard: StrictBool


class RecordingCommand(RecordingTarget):
    capture_id: UUID
    command_id: UUID
    sequence: Literal[1, 2]
    action: Action


class BeginRecording(RecordingCommand):
    action: Literal["start"] = "start"
    sequence: Literal[1] = 1
    start_valid_until: AwareDatetime
    capture_deadline: AwareDatetime
    audio_valid_until: AwareDatetime
    max_capture_ms: Duration


class EndRecording(RecordingCommand):
    action: Literal["stop"] = "stop"
    sequence: Literal[2] = 2
    discard: StrictBool


class WavManifest(ApiModel):
    mime: Literal["audio/wav"]
    byte_size: Annotated[StrictInt, Field(ge=pcm_size(MIN_DURATION_MS), le=pcm_size(STANDARD_DURATION_MS))]
    duration_ms: Duration
    sha256: Digest
    expires_at: AwareDatetime


class RecordingObservation(DeviceReply):
    media_version: MediaVersion
    binding_revision: Revision
    device_revision: Revision
    capture_id: UUID
    command_id: UUID
    sequence: Literal[1, 2]
    connection: Connection
    state: Literal["pending", "recording", "stopped", "rejected", "unknown"]
    observed_at: AwareDatetime
    receipt_id: UUID | None = None
    physical_receipt: StrictBool = False
    definitely_not_started: StrictBool = False
    audio: WavManifest | None = None

    @model_validator(mode="after")
    def evidence(self) -> Self:
        if self.state in ("recording", "stopped") and (not self.physical_receipt or self.receipt_id is None):
            raise ValueError("物理收音状态须绑定实际设备回执")
        if self.audio is not None and self.state != "stopped":
            raise ValueError("完成的录音只能随实际停录状态返回")
        if self.definitely_not_started and (self.sequence != 1 or self.state != "rejected"):
            raise ValueError("仅确切被拒绝的开始指令可确认未启动")
        return self


class WavChunkRequest(RecordingTarget):
    capture_id: UUID
    stopped_receipt_id: UUID
    sha256: Digest
    offset: Annotated[StrictInt, Field(ge=0)]
    length: ChunkSize


class WavChunk(DeviceReply):
    media_version: MediaVersion
    binding_revision: Revision
    capture_id: UUID
    stopped_receipt_id: UUID
    sha256: Digest
    offset: Annotated[StrictInt, Field(ge=0)]
    body_base64: Annotated[str, Field(min_length=4, max_length=MAX_CHUNK_BYTES * 4 // 3, repr=False)]


class CaptureView(ApiModel):
    capture_id: UUID
    binding_id: UUID
    child_id: UUID
    device_id: UUID
    binding_revision: Revision
    revision: Revision
    state: CaptureState
    connection: Connection
    start_command_id: UUID
    stop_command_id: UUID
    capture_deadline: AwareDatetime | None
    receipt_id: UUID | None
    observed_at: AwareDatetime | None
    discarded: StrictBool
    audio: WavManifest | None
