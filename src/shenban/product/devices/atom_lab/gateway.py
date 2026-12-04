import hmac
from datetime import datetime
from threading import Lock
from uuid import NAMESPACE_URL, UUID, uuid5

from shenban.product.devices.adapter import (
    ActionReceipt,
    ActionRequest,
    BindReceipt,
    BindRequest,
    BindResult,
    DeviceAdapter,
    DeviceSettings,
    DeviceTarget,
    Observation,
    PairRequest,
    ScanRequest,
    StartScan,
    denied,
    unavailable,
)
from shenban.product.devices.atom_lab import AtomLab
from shenban.product.devices.atom_lab.remote import PROTOCOL
from shenban.product.devices.models import (
    Candidate,
    DeviceCapabilities,
    DevicePolicy,
    PairingView,
    ProtocolApproval,
    ScanView,
    Telemetry,
)
from shenban.product.errors import ApiModel, ProductError

MODEL_ID = "m5stack-atom-echo-c008-c"
DISCOVERY_REF = "atom-echo-network"
CAPABILITIES = DeviceCapabilities(
    volume=None, noise=False, latency=False, playback=True, stop_recording=True, firmware=False
)


class AtomDeviceAdapter(DeviceAdapter):
    network_discovery = True

    def __init__(self, lab: AtomLab, instance_name: str, valid_until: datetime, key: bytes) -> None:
        from shenban.product.devices.atom_lab.media import AtomMedia

        super().__init__(
            DeviceSettings(
                allow_synthetic=True,
                policy=DevicePolicy(
                    approval_ref="synthetic-atom-echo-workflow-v2",
                    valid_until=valid_until,
                    telemetry_max_age_seconds=10,
                    scan_seconds=30,
                    pairing_seconds=45,
                    protocols=(
                        ProtocolApproval(
                            model_id=MODEL_ID,
                            protocol_version=PROTOCOL,
                            platforms=("web",),
                            capabilities=CAPABILITIES,
                        ),
                    ),
                ),
            )
        )
        self.configured = True
        self.lab = lab
        self.media = AtomMedia(lab)
        self.key = key
        self.lock = Lock()
        self.scans: dict[UUID, datetime] = {}
        self.unbound: dict[UUID, ActionReceipt] = {}
        device_id = uuid5(NAMESPACE_URL, f"shenban:{instance_name}:{MODEL_ID}")
        self.device = Candidate(
            device_id=device_id,
            name="Atom Echo 远端联测",
            identifier_suffix=device_id.hex[-6:].upper(),
            model_id=MODEL_ID,
            protocol_version=PROTOCOL,
            capabilities=CAPABILITIES,
            signal_dbm=None,
        )

    def binding_reference(self, binding_id: UUID) -> str:
        return hmac.digest(self.key, f"binding:{binding_id}".encode(), "sha256").hex()

    def check_device(self, device_id: UUID, version: str) -> None:
        if (device_id, version) != (self.device.device_id, PROTOCOL):
            raise denied()

    def online(self) -> bool:
        state = self.lab.snapshot()
        return state.online and state.protocol_version == PROTOCOL

    def telemetry(self) -> Telemetry:
        state = self.lab.snapshot()
        if not state.online or state.last_seen_at is None or state.protocol_version != PROTOCOL:
            raise unavailable()
        return Telemetry(
            observed_at=state.last_seen_at,
            connection="connected",
            device_revision=1,
            battery_percent=None,
            signal_dbm=None,
            volume=None,
            noise=None,
            latency=None,
            firmware_version_id=PROTOCOL,
        )

    def scan(self, operation: str, request: ScanRequest, now: datetime) -> ScanView:
        with self.lock:
            if isinstance(request, StartScan):
                if request.platform != "web" or request.platform_ref != DISCOVERY_REF:
                    raise denied()
                self.scans = {key: stamp for key, stamp in self.scans.items() if stamp > now}
                self.scans[request.scan_id] = request.expires_at
            deadline = self.scans.get(request.scan_id)
            if deadline is None:
                raise unavailable()
            if operation == "discovery/cancel":
                self.scans.pop(request.scan_id, None)
                return ScanView(scan_id=request.scan_id, status="cancelled", expires_at=deadline)
        if deadline <= now:
            return ScanView(scan_id=request.scan_id, status="expired", expires_at=deadline)
        return ScanView(
            scan_id=request.scan_id,
            status="complete",
            expires_at=deadline,
            candidates=(self.device,) if self.online() else (),
        )

    def pair(self, operation: str, request: PairRequest, now: datetime) -> PairingView:
        self.check_device(request.device_id, request.protocol_version)
        if operation == "pairing/start":
            self.lab.start_remote(request.pairing_id, "pair", 25_000, expires_at=request.expires_at)
        if operation == "pairing/cancel":
            self.lab.stop_remote(request.pairing_id)
        job = self.lab.read_remote(request.pairing_id)
        view = PairingView(
            pairing_id=request.pairing_id, device_id=request.device_id, status="waiting", expires_at=request.expires_at
        )
        if request.expires_at <= now:
            return view.model_copy(update={"status": "expired"})
        if job is None:
            return view.model_copy(update={"status": "unknown"})
        if job.status == "completed" and job.finished_at is not None and job.finished_at < request.expires_at:
            if operation == "pairing/cancel":
                return view.model_copy(update={"status": "cancelled"})
            return view.model_copy(update={"status": "confirmed", "physical_confirmation_at": job.finished_at})
        if job.status in ("cancelled", "stopped"):
            return view.model_copy(update={"status": "cancelled"})
        if job.status == "failed":
            return view.model_copy(update={"status": "rejected"})
        if job.status == "unknown":
            return view.model_copy(update={"status": "unknown"})
        return view

    def bind(self, request: BindRequest, now: datetime) -> BindResult:
        pair = self.pair("pairing/status", request, now)
        if pair.status != "confirmed":
            raise denied()
        receipt = BindReceipt(
            binding_id=request.binding_id,
            pairing_id=request.pairing_id,
            device=self.device,
            adapter_ref=self.binding_reference(request.binding_id),
            authenticated=True,
            physically_confirmed=True,
            capabilities_read=True,
            telemetry=self.telemetry(),
        )
        return BindResult(
            binding_id=request.binding_id,
            pairing_id=request.pairing_id,
            device_id=request.device_id,
            status="bound",
            receipt=receipt,
        )

    def target(self, request: DeviceTarget) -> None:
        self.check_device(request.device_id, request.protocol_version)
        if not hmac.compare_digest(request.adapter_ref.encode(), self.binding_reference(request.binding_id).encode()):
            raise denied()

    def binding_action(self, operation: str, body: ApiModel, now: datetime) -> ApiModel:
        if not isinstance(body, DeviceTarget):
            raise unavailable()
        self.target(body)
        with self.lock:
            if isinstance(body, ActionRequest) and body.operation_kind == "unbind":
                current = self.unbound.get(body.binding_id)
                if current is not None:
                    if current.operation_id != body.operation_id:
                        raise denied()
                    return current
                if operation != "devices/unbind" or not self.online():
                    raise unavailable()
                receipt = ActionReceipt(
                    operation_id=body.operation_id,
                    kind="unbind",
                    status="acknowledged",
                    binding_id=body.binding_id,
                    device_id=body.device_id,
                    protocol_version=body.protocol_version,
                    credentials_cleared=True,
                    ack_at=now,
                )
                self.unbound[body.binding_id] = receipt
                return receipt
            if body.binding_id in self.unbound:
                raise denied()
        if operation == "devices/telemetry":
            return Observation(
                binding_id=body.binding_id,
                device_id=body.device_id,
                protocol_version=body.protocol_version,
                telemetry=self.telemetry(),
            )
        if operation.startswith("media/"):
            return self.media.call(operation, body, now, self.telemetry())
        raise ProductError(409, "DEVICE_PROTOCOL_UNAVAILABLE", "当前实机固件未提供该项设备能力。")

    def call[Result: ApiModel](self, operation: str, request: ApiModel, result: type[Result], now: datetime) -> Result:
        self.require_policy(now)
        value: ApiModel
        if isinstance(request, ScanRequest):
            value = self.scan(operation, request, now)
        elif isinstance(request, BindRequest):
            value = self.bind(request, now)
        elif isinstance(request, PairRequest):
            value = self.pair(operation, request, now)
        else:
            value = self.binding_action(operation, request, now)
        return result.model_validate_json(value.model_dump_json(), strict=True)
