import hmac
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field, StrictBool, ValidationError

from shenban.product.devices.models import (
    Connection,
    Device,
    DeviceCapabilities,
    DevicePolicy,
    Digest,
    FirmwareApproval,
    Opaque,
    OperationView,
    Platform,
    ProtocolApproval,
    Revision,
    Telemetry,
    VolumeRange,
)
from shenban.product.errors import ApiModel, ProductError
from shenban.product.gateway import GatewayTransport
from shenban.product.identity.store import secret_digest


@dataclass(frozen=True)
class DeviceSettings:
    url: str | None = None
    token: str | None = field(default=None, repr=False)
    receipt_key: bytes | None = field(default=None, repr=False)
    policy: DevicePolicy | None = None
    allow_synthetic: bool = False

    @classmethod
    def from_environment(cls) -> DeviceSettings:
        url = os.environ.get("SHENBAN_DEVICE_ADAPTER_URL")
        token = os.environ.get("SHENBAN_DEVICE_ADAPTER_TOKEN")
        path = os.environ.get("SHENBAN_DEVICE_POLICY_PATH")
        try:
            key = bytes.fromhex(os.environ.get("SHENBAN_DEVICE_RECEIPT_KEY", ""))
            policy = DevicePolicy.model_validate_json(Path(path).read_bytes(), strict=True) if path else None
        except (OSError, ValueError):
            return cls()
        return cls(url, token, key, policy, os.environ.get("SHENBAN_DEVICE_ALLOW_SYNTHETIC") == "1")


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "当前设备服务、协议或确认回执不可用", retryable=True)


def denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "当前会话或设备权限无法核验")


class GatewayMessage(ApiModel):
    challenge: UUID
    payload: Annotated[str, Field(max_length=512 * 1024, repr=False)]


class SignedDeviceReceipt(GatewayMessage):
    signature: Digest


def receipt_signature(key: bytes, operation: str, challenge: UUID, request_payload: str, receipt_payload: str) -> str:
    message = "\n".join(
        ("shenban-device-v1", operation, str(challenge), secret_digest(request_payload), receipt_payload)
    )
    return hmac.digest(key, message.encode("utf-8"), "sha256").hex()


class DeviceTarget(ApiModel):
    binding_id: UUID
    device_id: UUID
    protocol_version: Opaque
    adapter_ref: Annotated[Opaque, Field(repr=False)]


class Observation(ApiModel):
    binding_id: UUID
    device_id: UUID
    protocol_version: Opaque
    telemetry: Telemetry


class ScanRequest(ApiModel):
    scan_id: UUID


class StartScan(ScanRequest):
    child_id: UUID
    session_id: UUID
    platform: Platform
    platform_ref: Annotated[Opaque, Field(repr=False)]
    expires_at: AwareDatetime


class PairRequest(ApiModel):
    scan_id: UUID
    pairing_id: UUID
    device_id: UUID
    protocol_version: Opaque
    expires_at: AwareDatetime


class BindRequest(PairRequest):
    binding_id: UUID


class BindReceipt(ApiModel):
    binding_id: UUID
    pairing_id: UUID
    device: Device
    adapter_ref: Annotated[Opaque, Field(repr=False)]
    authenticated: StrictBool
    physically_confirmed: StrictBool
    capabilities_read: StrictBool
    telemetry: Telemetry


class BindResult(ApiModel):
    binding_id: UUID
    pairing_id: UUID
    device_id: UUID
    status: Literal["pending", "bound", "rejected"]
    receipt: BindReceipt | None = None


class ActionRequest(DeviceTarget):
    operation_id: UUID
    operation_kind: Literal["command", "unbind", "upgrade", "recover"]


class ActionReceipt(OperationView):
    binding_id: UUID
    device_id: UUID
    protocol_version: Opaque
    credentials_cleared: StrictBool = False
    image_verified: StrictBool = False
    installed_version_id: Opaque | None = None
    package_sha256: Digest | None = None
    definitely_not_applied: StrictBool = False


class CommandRequest(ActionRequest):
    command_type: Literal["set_volume", "noise", "latency"]
    desired_value: int | bool
    expected_device_revision: Revision


class FirmwareRequest(DeviceTarget):
    model_id: Opaque
    current_version_id: Opaque
    expected_device_revision: Revision
    release: FirmwareApproval


class PreflightReceipt(ApiModel):
    binding_id: UUID
    device_id: UUID
    model_id: Opaque
    protocol_version: Opaque
    current_version_id: Opaque
    firmware_version_id: Opaque
    package_sha256: Digest
    signing_key_id: Opaque
    signature_valid: StrictBool
    recovery_plan_id: Opaque
    recovery_available: StrictBool
    reference: Annotated[Opaque, Field(repr=False)]
    valid_until: AwareDatetime


class UpgradeRequest(ActionRequest):
    expected_device_revision: Revision
    firmware_version_id: Opaque
    package_sha256: Digest
    preflight_ref: Annotated[Opaque, Field(repr=False)]


class RecoveryRequest(ActionRequest):
    upgrade_job_id: UUID
    original_version_id: Opaque
    firmware_version_id: Opaque
    recovery_plan_id: Opaque


class DeviceAdapter:
    def __init__(self, config: DeviceSettings) -> None:
        self.config = config
        self.transport = GatewayTransport(config.url, config.token, failure=unavailable, denied=denied)
        self.configured = self._configured(config)

    @staticmethod
    def _configured(config: DeviceSettings) -> bool:
        if not config.url or not config.token or not config.receipt_key or len(config.receipt_key) < 32:
            return False
        if not config.token.isascii() or any(char.isspace() or not char.isprintable() for char in config.token):
            return False
        if any(char.isspace() or not char.isprintable() for char in config.url):
            return False
        try:
            target = urlsplit(config.url)
            port = target.port
        except ValueError:
            return False
        return (
            target.scheme == "https"
            and bool(target.hostname)
            and (port is None or port > 0)
            and target.username is None
            and target.password is None
            and "?" not in config.url
            and "#" not in config.url
        )

    def policy(self, now: datetime) -> DevicePolicy | None:
        config = self.config
        if not self.configured:
            return None
        return config.policy if config.policy is not None and now < config.policy.valid_until else None

    def require_policy(self, now: datetime) -> DevicePolicy:
        policy = self.policy(now)
        if policy is None:
            raise unavailable()
        return policy

    def call[Result: ApiModel](self, operation: str, request: ApiModel, result: type[Result], now: datetime) -> Result:
        self.require_policy(now)
        key = self.config.receipt_key
        if key is None:
            raise unavailable()
        message = GatewayMessage(challenge=uuid4(), payload=request.model_dump_json(by_alias=True))
        reply = self.transport.post(operation, message, SignedDeviceReceipt, verify=True)
        if reply.challenge != message.challenge or not hmac.compare_digest(
            reply.signature, receipt_signature(key, operation, message.challenge, message.payload, reply.payload)
        ):
            raise unavailable()
        try:
            return result.model_validate_json(reply.payload, strict=True)
        except ValidationError:
            raise unavailable() from None

    def protocol(self, device: Device, now: datetime, platform: Platform | None = None) -> ProtocolApproval:
        policy = self.require_policy(now)
        for value in policy.protocols:
            if (value.model_id, value.protocol_version) == (device.model_id, device.protocol_version) and (
                platform is None or platform in value.platforms
            ):
                return value
        raise ProductError(409, "DEVICE_PROTOCOL_UNAVAILABLE", "该设备型号、协议或平台尚未获准使用")

    def approved_capabilities(
        self, device: Device, now: datetime, platform: Platform | None = None
    ) -> DeviceCapabilities:
        policy = self.protocol(device, now, platform).capabilities
        actual = device.capabilities
        volume = None
        if policy.volume is not None and actual.volume is not None:
            low, high = (
                max(policy.volume.minimum, actual.volume.minimum),
                min(policy.volume.maximum, actual.volume.maximum),
            )
            if low <= high:
                volume = VolumeRange(minimum=low, maximum=high)
        return DeviceCapabilities(
            volume=volume,
            noise=policy.noise and actual.noise,
            latency=policy.latency and actual.latency,
            playback=policy.playback and actual.playback,
            stop_recording=policy.stop_recording and actual.stop_recording,
            firmware=policy.firmware and actual.firmware,
        )

    def live(self, telemetry: Telemetry, now: datetime) -> Connection:
        limit = timedelta(seconds=self.require_policy(now).telemetry_max_age_seconds)
        if not now - limit < telemetry.observed_at <= now:
            return "unknown"
        return telemetry.connection
