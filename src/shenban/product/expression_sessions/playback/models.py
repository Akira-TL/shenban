from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from shenban.product.devices.models import Opaque
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.scenes.models import Revision

Target = Literal["phone", "device"]
Status = Literal["requested", "playing", "paused", "ended", "stopped", "failed"]
EventType = Literal["started", "paused", "resumed", "ended", "stopped", "failed"]
PresetKey = Literal["standard", "sunshine", "gentle", "energetic"]
Milliseconds = Annotated[int, Field(strict=True, ge=0)]


class PlaybackInput(FrozenModel):
    confirmed_revision: Revision
    voice_id: UUID
    voice_version: UUID
    target: Target
    device_id: UUID | None = None

    @model_validator(mode="after")
    def validate_target(self) -> Self:
        if (self.target == "device") != (self.device_id is not None):
            raise ValueError("设备播放需明确设备，手机播放无需设备标识")
        return self


class PlaybackReceipt(FrozenModel):
    playback_id: UUID
    status: Literal["requested"] = "requested"
    audio_url: str


class DeviceReceiptReference(FrozenModel):
    receipt_ref: Annotated[Opaque, Field(repr=False)]


class PlaybackEvent(FrozenModel):
    event_id: UUID
    type: EventType
    position_ms: Milliseconds
    device_receipt: DeviceReceiptReference | None = None


class PlaybackAttempt(FrozenModel):
    playback_id: UUID
    child_id: UUID
    session_id: UUID
    confirmed_revision: Revision
    voice_id: UUID
    voice_version_id: UUID
    target: Target = "phone"
    device_id: UUID | None = None
    status: Status
    position_ms: Milliseconds = 0
    duration_ms: Milliseconds | None = None
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    error_code: Literal["PLAYBACK_FAILED"] | None = None
    created_at: AwareDatetime
    revision: Revision

    @model_validator(mode="after")
    def exact_target(self) -> Self:
        if (self.target == "device") != (self.device_id is not None):
            raise ValueError("播放记录须绑定所选输出设备")
        return self


class PresetVoice(FrozenModel):
    voice_id: UUID
    child_id: None = None
    version_id: UUID
    version: Literal[1] = 1
    kind: Literal["preset"] = "preset"
    preset_key: PresetKey = "standard"
    consent_id: None = None
    source_sample_ids: tuple[UUID, ...] = ()
    safety_report_id: None = None
    label: str = "普通话预设"
    status: Literal["ready", "unavailable"]
    enabled: bool
    disabled_reason: str | None


class VoiceDirectory(FrozenModel):
    voices: tuple[PresetVoice, ...]
    selected_voice_id: UUID | None
