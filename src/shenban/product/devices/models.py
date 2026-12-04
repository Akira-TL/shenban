from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, SecretStr, StrictBool, StrictInt, StringConstraints, model_validator

from shenban.product.errors import ApiModel

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Opaque = Annotated[str, StringConstraints(pattern=r"^[\x21-\x7e]{1,512}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Revision = Annotated[StrictInt, Field(ge=1)]
Percent = Annotated[StrictInt, Field(ge=0, le=100)]
Signal = Annotated[StrictInt, Field(ge=-150, le=0)]
Setting = Literal["set_volume", "noise", "latency"]
Platform = Literal["android", "ios", "web"]
Connection = Literal["connected", "disconnected", "unknown"]
SensitiveAction = Literal["unbind", "upgrade", "recover"]


class VolumeRange(ApiModel):
    minimum: Percent
    maximum: Percent
    step: Annotated[StrictInt, Field(ge=1, le=100)] = Field(default=1, exclude_if=lambda value: value == 1)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.minimum > self.maximum:
            raise ValueError("设备音量范围无效")
        return self

    def contains(self, value: int) -> bool:
        return self.minimum <= value <= self.maximum and (value - self.minimum) % self.step == 0

    def intersection(self, actual: Self) -> Self | None:
        shared = tuple(value for value in range(self.minimum, self.maximum + 1, self.step) if actual.contains(value))
        if not shared:
            return None
        step = shared[1] - shared[0] if len(shared) > 1 else 1
        return type(self)(minimum=shared[0], maximum=shared[-1], step=step)


class DeviceCapabilities(ApiModel):
    volume: VolumeRange | None
    noise: StrictBool
    latency: StrictBool
    playback: StrictBool
    stop_recording: StrictBool
    firmware: StrictBool


class Device(ApiModel):
    device_id: UUID
    name: Label
    identifier_suffix: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]{4,12}$")]
    model_id: Opaque
    protocol_version: Opaque
    capabilities: DeviceCapabilities


class Candidate(Device):
    signal_dbm: Signal | None


class Telemetry(ApiModel):
    observed_at: AwareDatetime
    connection: Literal["connected", "disconnected"]
    device_revision: Revision
    battery_percent: Percent | None
    signal_dbm: Signal | None
    volume: Percent | None
    noise: StrictBool | None
    latency: StrictBool | None
    firmware_version_id: Opaque | None


class Binding(Device):
    binding_id: UUID
    child_id: UUID
    guardian_id: UUID
    status: Literal["bound", "unbinding", "unbound"]
    revision: Revision
    paired_at: AwareDatetime


class FirmwareChoice(ApiModel):
    firmware_version_id: Opaque
    minimum_battery_percent: Percent
    recovery_instructions: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class OperationView(ApiModel):
    operation_id: UUID
    kind: Literal["command", "unbind", "upgrade", "recover"]
    status: Literal[
        "queued",
        "sent",
        "unknown",
        "acknowledged",
        "read_back",
        "failed",
        "updating",
        "verifying",
        "recovery_required",
        "succeeded",
        "recovering",
        "recovered",
    ]
    command_type: Setting | None = None
    actual_value: StrictInt | StrictBool | None = None
    device_revision: Revision | None = None
    ack_at: AwareDatetime | None = None
    progress: Percent | None = None
    firmware_version_id: Opaque | None = None
    recovery_instructions: str | None = None


class BindingStatus(ApiModel):
    binding: Binding
    telemetry: Telemetry | None
    connection: Connection
    firmware_choices: tuple[FirmwareChoice, ...]
    active_operation: OperationView | None
    latest_operation: OperationView | None


class DeviceWorkspace(ApiModel):
    child_id: UUID
    nickname: str
    configured: bool
    guardian_controls: bool
    platforms: tuple[Platform, ...]
    bindings: tuple[Binding, ...]
    network_discovery: bool = Field(default=False, exclude_if=lambda value: not value)


class ScanInput(ApiModel):
    child_id: UUID
    platform: Platform
    platform_ref: Opaque


class ScanView(ApiModel):
    scan_id: UUID
    status: Literal["scanning", "complete", "cancelled", "expired", "unknown", "denied", "blocked", "unsupported"]
    expires_at: AwareDatetime
    candidates: tuple[Candidate, ...] = ()


class PairingInput(ApiModel):
    device_id: UUID


class PairingView(ApiModel):
    pairing_id: UUID
    device_id: UUID
    status: Literal["waiting", "confirmed", "cancelled", "rejected", "expired", "unknown", "bound"]
    expires_at: AwareDatetime
    physical_confirmation_at: AwareDatetime | None = None
    binding_id: UUID | None = None


class BindInput(ApiModel):
    child_id: UUID
    device_id: UUID
    pairing_proof: UUID
    protocol_version: Opaque


class CommandInput(ApiModel):
    command_id: UUID
    type: Setting
    desired_value: StrictInt | StrictBool
    expected_device_revision: Revision

    @model_validator(mode="after")
    def parameter_type(self) -> Self:
        if self.type == "set_volume" and type(self.desired_value) is int and 0 <= self.desired_value <= 100:
            return self
        if self.type != "set_volume" and type(self.desired_value) is bool:
            return self
        raise ValueError("音量须为范围内整数，开关须为布尔值")


class GuardianScope(ApiModel):
    action: SensitiveAction
    expected_revision: Revision
    firmware_version_id: Opaque | None = None
    upgrade_job_id: UUID | None = None

    @model_validator(mode="after")
    def target(self) -> Self:
        match self.action:
            case "unbind" if self.firmware_version_id is None and self.upgrade_job_id is None:
                return self
            case "upgrade" if self.firmware_version_id is not None and self.upgrade_job_id is None:
                return self
            case "recover" if self.firmware_version_id is None and self.upgrade_job_id is not None:
                return self
        raise ValueError("核验范围与所选设备操作不一致")


class ConfirmGuardian(GuardianScope):
    credential: Annotated[SecretStr, Field(min_length=1, max_length=4096)]


class DeviceGuardianProof(ApiModel):
    guardian_proof_ref: Opaque
    valid_until: AwareDatetime


class UnbindInput(ApiModel):
    expected_revision: Revision
    guardian_proof_ref: Opaque


class UpgradeInput(ApiModel):
    firmware_version_id: Opaque
    guardian_proof_ref: Opaque


class RecoverInput(ApiModel):
    guardian_proof_ref: Opaque


class FirmwareApproval(FirmwareChoice):
    from_versions: Annotated[tuple[Opaque, ...], Field(min_length=1)]
    package_sha256: Digest
    signing_key_id: Opaque
    recovery_plan_id: Opaque


class ProtocolApproval(ApiModel):
    model_id: Opaque
    protocol_version: Opaque
    platforms: Annotated[tuple[Platform, ...], Field(min_length=1)]
    capabilities: DeviceCapabilities
    firmware: tuple[FirmwareApproval, ...] = ()

    @model_validator(mode="after")
    def distinct_firmware(self) -> Self:
        versions = {item.firmware_version_id for item in self.firmware}
        if len(versions) != len(self.firmware):
            raise ValueError("同一设备协议中的固件版本必须唯一")
        if any(item.firmware_version_id in item.from_versions for item in self.firmware):
            raise ValueError("目标固件版本不能等同于来源版本")
        return self


class DevicePolicy(ApiModel):
    approval_ref: Opaque
    valid_until: AwareDatetime
    telemetry_max_age_seconds: Annotated[StrictInt, Field(ge=1, le=60)]
    scan_seconds: Annotated[StrictInt, Field(ge=1, le=60)]
    pairing_seconds: Annotated[StrictInt, Field(ge=1, le=300)]
    protocols: Annotated[tuple[ProtocolApproval, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def distinct_protocols(self) -> Self:
        if len({(item.model_id, item.protocol_version) for item in self.protocols}) != len(self.protocols):
            raise ValueError("设备型号及协议版本必须唯一")
        return self
