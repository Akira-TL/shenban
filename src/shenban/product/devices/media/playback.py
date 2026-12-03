from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt

from shenban.product.devices.adapter import DeviceTarget
from shenban.product.devices.bindings import MediaReceiptInput
from shenban.product.devices.models import Connection, Digest, Opaque, Revision
from shenban.product.errors import ApiModel

MAX_CHUNK_BYTES = 192 * 1024
Action = Literal["start", "pause", "resume", "stop"]
Sequence = Annotated[StrictInt, Field(ge=1)]
Bytes = Annotated[StrictInt, Field(ge=1)]


class DeviceReply(ApiModel):
    binding_id: UUID
    device_id: UUID
    protocol_version: Opaque

    def matches(self, target: DeviceTarget) -> bool:
        return (self.binding_id, self.device_id, self.protocol_version) == (
            target.binding_id,
            target.device_id,
            target.protocol_version,
        )


class PlaybackContract(DeviceReply):
    media_version: Literal["shenban-device-playback-v1"]
    audio_mime: Literal["audio/wav"]
    max_chunk_bytes: Annotated[StrictInt, Field(ge=1, le=MAX_CHUNK_BYTES)]
    ordered_commands: Literal[True]
    stop_on_disconnect: Literal[True]


class PlaybackTarget(DeviceTarget):
    playback_id: UUID
    binding_revision: Revision
    expected_device_revision: Revision


class StageAudio(PlaybackTarget):
    sha256: Digest
    byte_size: Bytes
    offset: Annotated[StrictInt, Field(ge=0)]
    body_base64: Annotated[str, Field(max_length=MAX_CHUNK_BYTES * 4 // 3, repr=False)]
    valid_until: AwareDatetime


class StagedAudio(DeviceReply):
    playback_id: UUID
    sha256: Digest
    offset: Annotated[StrictInt, Field(ge=0)]
    stored_bytes: Bytes
    stored: StrictBool


class PlaybackCommand(PlaybackTarget):
    command_id: UUID
    sequence: Sequence
    action: Action
    valid_until: AwareDatetime
    confirmed_revision: Revision
    voice_id: UUID
    voice_version: UUID
    sha256: Digest | None = None
    byte_size: Bytes | None = None


class ReadPlayback(PlaybackTarget):
    command_id: UUID
    sequence: Sequence
    after_event_id: UUID | None = None


class PlaybackResult(DeviceReply):
    playback_id: UUID
    command_id: UUID
    sequence: Sequence
    connection: Connection
    delivery: Literal["accepted", "pending", "rejected", "unknown"]
    definitely_not_applied: StrictBool = False
    events: Annotated[tuple[MediaReceiptInput, ...], Field(max_length=12)] = ()
