import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from shenban.product.devices.action_store import ensure_idle
from shenban.product.devices.adapter import unavailable
from shenban.product.devices.bindings import DeviceBindings
from shenban.product.devices.media import recording_store as store
from shenban.product.devices.media.recording_contract import (
    Action,
    BeginRecording,
    CaptureCapability,
    CaptureView,
    EndRecording,
    RecordingCommand,
    RecordingContract,
    RecordingObservation,
    RecordingProbe,
    RecordingTarget,
    ReserveCapture,
    StartCapture,
    StopCapture,
)
from shenban.product.devices.media.store import require_idle as require_playback_idle
from shenban.product.devices.store import BindingRecord, audit_device, binding_claimed, conflict, mismatch, transaction
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.recording_uploads.authority import request_binding
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recording_uploads.policy import permit
from shenban.product.recording_uploads.service import UploadService
from shenban.product.recordings.limits import MIN_DURATION_MS

RESERVATION = timedelta(seconds=45)
START_VALIDITY = timedelta(seconds=10)


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前儿童及设备可访问的外设录音")


def unconfirmed() -> ProductError:
    return ProductError(409, "DEVICE_RECEIPT_UNCONFIRMED", "外设的物理录音状态尚未核实", retryable=True)


def unsupported() -> ProductError:
    return ProductError(409, "DEVICE_CAPABILITY_UNAVAILABLE", "该绑定没有获准的外设采音和停录能力")


@dataclass(frozen=True)
class CaptureAuthority:
    digest: str
    scope: UploadBinding
    permit_id: str
    max_duration_ms: int
    valid_until: datetime
    retention_until: datetime


class DeviceRecordings:
    def __init__(self, bindings: DeviceBindings, uploads: UploadService) -> None:
        self.bindings, self.uploads = bindings, uploads
        self.access, self.adapter = bindings.access, bindings.adapter

    def local_binding(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
        *,
        starting: bool = False,
    ) -> BindingRecord:
        record, scope = self.bindings.authority.for_binding(conn, session, identifier)
        now = self.access.clock()
        if record.view.status != "bound" or binding_claimed(conn, record.view.device_id):
            raise missing()
        self.bindings.authority.enable(conn, scope, now)
        self.adapter.protocol(record.view, now)
        if starting:
            ensure_idle(conn, record)
            if not self.adapter.approved_capabilities(record.view, now).stop_recording:
                raise unsupported()
            require_playback_idle(conn, record.view.device_id, now)
        return record

    def permissions(self, conn: sqlite3.Connection, session: ActiveSession, child_id: UUID) -> CaptureAuthority:
        scope = request_binding(conn, self.access, session, str(child_id), "service")
        context = self.uploads.upload_context(conn, scope)
        now = self.access.clock()
        allowed = permit(conn, scope, now)
        if allowed is None or not context.available or context.fixture_only:
            raise ProductError(
                503, "CAPTURE_POLICY_UNAVAILABLE", context.reason or "实际外设采音需有效的采集及保留许可"
            )
        consent = conn.execute(
            "SELECT expires_at FROM product_consents WHERE consent_id=?",
            (context.consent_id,),
        ).fetchone()
        if consent is None:
            raise missing()
        expiry = min(
            session.expires_at, store.instant(allowed["valid_until"]), self.adapter.require_policy(now).valid_until
        )
        if consent["expires_at"] is not None:
            expiry = min(expiry, store.instant(consent["expires_at"]))
        if expiry <= now:
            raise missing()
        return CaptureAuthority(
            secret_digest(scope.model_dump_json()),
            scope,
            allowed["permit_id"],
            context.max_duration_ms,
            expiry,
            min(expiry, store.instant(allowed["retention_until"])),
        )

    def original(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        row: sqlite3.Row,
    ) -> CaptureAuthority:
        if (row["session_id"], row["actor_id"]) != (session.session_id, session.identity.user_id):
            raise missing()
        value = self.permissions(conn, session, UUID(row["child_id"]))
        if (row["authority_digest"], row["permit_id"]) != (value.digest, value.permit_id):
            raise missing()
        return value

    def authorized_view(self, conn: sqlite3.Connection, session: ActiveSession, row: sqlite3.Row) -> CaptureView:
        show_audio = False
        if row["state"] == "stopped" and not row["discarded"]:
            try:
                self.original(conn, session, row)
                show_audio = True
            except ProductError:
                pass
        return store.view(row, self.access.clock(), include_audio=show_audio)

    def owned(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        capture: UUID,
        *,
        starting: bool = False,
    ) -> tuple[sqlite3.Row, BindingRecord]:
        row = store.get(conn, capture)
        if row is None:
            raise missing()
        record = self.local_binding(conn, session, UUID(row["binding_id"]), starting=starting)
        if (
            str(record.view.child_id),
            str(record.view.device_id),
            record.view.revision,
        ) != (row["child_id"], row["device_id"], row["binding_revision"]):
            raise missing()
        return row, record

    @staticmethod
    def target(record: BindingRecord, device_revision: int) -> RecordingTarget:
        return RecordingTarget(
            **record.target().model_dump(),
            binding_revision=record.view.revision,
            expected_device_revision=device_revision,
        )

    def probe(self, session: ActiveSession, binding: UUID) -> tuple[BindingRecord, RecordingContract]:
        with transaction(self.access.settings) as conn:
            record = self.local_binding(conn, session, binding, starting=True)
            self.permissions(conn, session, record.view.child_id)
        observed, connection = self.bindings.observe(session, binding)
        telemetry = observed.telemetry
        if connection != "connected" or telemetry is None or telemetry.firmware_version_id is None:
            raise ProductError(409, "DEVICE_NOT_CONNECTED", "当前设备连接和固件版本尚未核对")
        target = self.target(observed, telemetry.device_revision)
        reply = self.adapter.call(
            "media/recording/capabilities",
            RecordingProbe(**target.model_dump(), firmware_version_id=telemetry.firmware_version_id),
            RecordingContract,
            self.access.clock(),
        )
        if not reply.matches(target) or (reply.binding_revision, reply.device_revision, reply.firmware_version_id) != (
            target.binding_revision,
            target.expected_device_revision,
            telemetry.firmware_version_id,
        ):
            raise unsupported()
        return observed, reply

    def match_record(
        self, current: BindingRecord, probed: BindingRecord, contract: RecordingContract, now: datetime
    ) -> None:
        telemetry = current.telemetry
        if (
            current.view != probed.view
            or current.adapter_ref != probed.adapter_ref
            or telemetry is None
            or (telemetry.device_revision, telemetry.firmware_version_id)
            != (
                contract.device_revision,
                contract.firmware_version_id,
            )
        ):
            raise conflict(current.view.revision)
        if self.adapter.live(telemetry, now) != "connected":
            raise ProductError(409, "DEVICE_NOT_CONNECTED", "当前设备连接已变化，请重新核对")
        limit = timedelta(seconds=self.adapter.require_policy(now).telemetry_max_age_seconds)
        if not now - limit < contract.observed_at <= now:
            raise unsupported()

    def capability(self, session: ActiveSession, binding: UUID) -> CaptureCapability:
        observed, contract = self.probe(session, binding)
        with transaction(self.access.settings) as conn:
            current = self.local_binding(conn, session, binding, starting=True)
            self.match_record(current, observed, contract, self.access.clock())
            allowed = self.permissions(conn, session, current.view.child_id)
            return CaptureCapability(
                child_id=current.view.child_id,
                binding_id=binding,
                device_id=current.view.device_id,
                binding_revision=current.view.revision,
                device_revision=contract.device_revision,
                max_capture_ms=min(contract.max_capture_ms, allowed.max_duration_ms),
                audio_mime=contract.audio_mime,
            )

    def replay_reservation(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        binding: UUID,
        body: ReserveCapture,
    ) -> CaptureView | None:
        current = self.local_binding(conn, session, binding)
        row = store.get(conn, body.capture_id)
        if row is None:
            return None
        self.original(conn, session, row)
        if (
            row["binding_id"],
            row["binding_revision"],
            row["device_revision"],
            row["child_id"],
        ) != (
            str(binding),
            body.expected_binding_revision,
            body.expected_device_revision,
            str(current.view.child_id),
        ):
            raise mismatch()
        if current.view.revision != row["binding_revision"]:
            raise conflict(current.view.revision)
        return self.authorized_view(conn, session, row)

    def reserve(self, session: ActiveSession, binding: UUID, body: ReserveCapture) -> CaptureView:
        with transaction(self.access.settings) as conn:
            previous = self.replay_reservation(conn, session, binding, body)
            if previous is not None:
                return previous
        observed, contract = self.probe(session, binding)
        with transaction(self.access.settings, write=True) as conn:
            previous = self.replay_reservation(conn, session, binding, body)
            if previous is not None:
                return previous
            record = self.local_binding(conn, session, binding, starting=True)
            now = self.access.clock()
            self.match_record(record, observed, contract, now)
            if (body.expected_binding_revision, body.expected_device_revision) != (
                record.view.revision,
                contract.device_revision,
            ):
                raise conflict(record.view.revision)
            store.expire_reservations(conn, binding, now)
            store.require_idle(conn, record.view.device_id, now)
            authority = self.permissions(conn, session, record.view.child_id)
            conn.execute(
                "INSERT INTO product_device_captures (capture_id,binding_id,child_id,device_id,session_id,actor_id,"
                "binding_revision,device_revision,firmware_version,authority_digest,permit_id,max_capture_ms,"
                "max_chunk_bytes,reserved_until,state,connection,revision) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'reserved','connected',1)",
                (
                    str(body.capture_id),
                    str(binding),
                    str(record.view.child_id),
                    str(record.view.device_id),
                    session.session_id,
                    session.identity.user_id,
                    record.view.revision,
                    contract.device_revision,
                    contract.firmware_version_id,
                    authority.digest,
                    authority.permit_id,
                    min(contract.max_capture_ms, authority.max_duration_ms),
                    contract.max_chunk_bytes,
                    min(now + RESERVATION, authority.valid_until).timestamp(),
                ),
            )
            store.bind_consent(conn, body.capture_id, authority.scope)
            row, _ = self.owned(conn, session, body.capture_id)
            return self.authorized_view(conn, session, row)

    def current(self, session: ActiveSession, binding: UUID) -> CaptureView | None:
        with transaction(self.access.settings, write=True) as conn:
            record = self.local_binding(conn, session, binding)
            now = self.access.clock()
            store.expire_reservations(conn, binding, now)
            row = store.occupied(conn, record.view.device_id, now, binding_id=binding)
            if row is None:
                return None
            owned, _ = self.owned(conn, session, UUID(row["capture_id"]))
            return self.authorized_view(conn, session, owned)

    def start(self, session: ActiveSession, capture: UUID, body: StartCapture, request_id: str) -> CaptureView:
        if body.command_id != store.command_id(capture, "start"):
            raise mismatch()
        with transaction(self.access.settings) as conn:
            row, record = self.owned(conn, session, capture)
            self.original(conn, session, row)
            if row["start_at"] is not None and row["start_revision"] != body.expected_revision:
                raise mismatch()
            if row["start_at"] is not None or row["state"] != "reserved":
                return self.authorized_view(conn, session, row)
            store.require_idle(conn, record.view.device_id, self.access.clock(), except_capture=capture)
            binding = UUID(row["binding_id"])
        observed, connection = self.bindings.observe(session, binding)
        with transaction(self.access.settings, write=True) as conn:
            row, record = self.owned(conn, session, capture)
            allowed = self.original(conn, session, row)
            store.bind_consent(conn, capture, allowed.scope)
            if row["start_at"] is not None and row["start_revision"] != body.expected_revision:
                raise mismatch()
            if row["start_at"] is not None or row["state"] != "reserved":
                return self.authorized_view(conn, session, row)
            if row["revision"] != body.expected_revision:
                raise conflict(row["revision"])
            record = self.local_binding(conn, session, binding, starting=True)
            telemetry = record.telemetry
            now = self.access.clock()
            store.require_idle(conn, record.view.device_id, now, except_capture=capture)
            if (
                connection != "connected"
                or record.view != observed.view
                or telemetry is None
                or self.adapter.live(telemetry, now) != "connected"
                or (telemetry.device_revision, telemetry.firmware_version_id)
                != (row["device_revision"], row["firmware_version"])
                or row["reserved_until"] <= now.timestamp()
            ):
                raise ProductError(409, "DEVICE_NOT_CONNECTED", "原录音预留、设备版本或连接已变化，请重新核对")
            deadline = min(now + timedelta(milliseconds=row["max_capture_ms"]), allowed.valid_until)
            span = int((deadline - now).total_seconds() * 1000)
            if span < MIN_DURATION_MS:
                raise missing()
            wire = BeginRecording(
                **self.target(record, row["device_revision"]).model_dump(),
                capture_id=capture,
                command_id=body.command_id,
                start_valid_until=min(deadline, now + START_VALIDITY),
                capture_deadline=deadline,
                audio_valid_until=allowed.retention_until,
                max_capture_ms=span,
            )
            conn.execute(
                "UPDATE product_device_captures SET state='starting',connection='unknown',revision=revision+1,"
                "start_at=?,start_revision=?,start_valid_until=?,capture_deadline=?,audio_valid_until=? "
                "WHERE capture_id=?",
                (
                    now.timestamp(),
                    body.expected_revision,
                    wire.start_valid_until.timestamp(),
                    deadline.timestamp(),
                    wire.audio_valid_until.timestamp(),
                    str(capture),
                ),
            )
            audit_device(
                conn,
                session.identity.user_id,
                record.view.child_id,
                capture,
                "device.capture_start_requested",
                row["revision"] + 1,
                ("state", "captureDeadline"),
                request_id,
                now,
            )
        return self.exchange(session, wire, "media/recording/start")

    def stop(self, session: ActiveSession, capture: UUID, body: StopCapture, request_id: str) -> CaptureView:
        if body.command_id != store.command_id(capture, "stop"):
            raise mismatch()
        with transaction(self.access.settings, write=True) as conn:
            row, record = self.owned(conn, session, capture)
            if body.expected_binding_revision != row["binding_revision"]:
                raise conflict(record.view.revision)
            discard = (
                body.discard or row["session_id"] != session.session_id or row["actor_id"] != session.identity.user_id
            )
            wire = self.prepare_stop(conn, row, record, discard, session.identity.user_id, request_id)
            if wire is None:
                current, _ = self.owned(conn, session, capture)
                return self.authorized_view(conn, session, current)
        return self.exchange(session, wire, "media/recording/stop")

    def prepare_stop(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        record: BindingRecord,
        discard: bool,
        actor_id: str,
        request_id: str,
    ) -> EndRecording | None:
        capture = UUID(row["capture_id"])
        if discard and not row["discarded"]:
            conn.execute(
                "UPDATE product_device_captures SET discarded=1,revision=revision+1 WHERE capture_id=?",
                (str(capture),),
            )
        if row["state"] in store.TERMINAL or row["start_at"] is None:
            if row["state"] == "reserved":
                conn.execute(
                    "UPDATE product_device_captures SET state='cancelled',discarded=1,connection='unknown',"
                    "revision=revision+1 WHERE capture_id=?",
                    (str(capture),),
                )
            return None
        stop_discards = bool(row["stop_discards"])
        if row["stop_at"] is None:
            now = self.access.clock()
            stop_discards = discard or bool(row["discarded"])
            revision = conn.execute(
                "UPDATE product_device_captures SET state='stopping',connection='unknown',revision=revision+1,"
                "stop_at=?,stop_discards=? WHERE capture_id=? RETURNING revision",
                (now.timestamp(), int(stop_discards), str(capture)),
            ).fetchone()[0]
            audit_device(
                conn,
                actor_id,
                record.view.child_id,
                capture,
                "device.capture_stop_requested",
                revision,
                ("state",),
                request_id,
                now,
            )
        return EndRecording(
            **self.target(record, row["device_revision"]).model_dump(),
            capture_id=capture,
            command_id=store.command_id(capture, "stop"),
            discard=stop_discards,
        )

    def status(self, session: ActiveSession, capture: UUID) -> CaptureView:
        with transaction(self.access.settings) as conn:
            row, record = self.owned(conn, session, capture)
            if row["state"] in store.TERMINAL or row["start_at"] is None:
                return self.authorized_view(conn, session, row)
            action: Action = "stop" if row["stop_at"] is not None else "start"
            wire = RecordingCommand(
                **self.target(record, row["device_revision"]).model_dump(),
                capture_id=capture,
                command_id=store.command_id(capture, action),
                sequence=2 if action == "stop" else 1,
                action=action,
            )
        return self.exchange(session, wire, "media/recording/status")

    def exchange(self, session: ActiveSession, wire: RecordingCommand, operation: str) -> CaptureView:
        try:
            value = self.adapter.call(operation, wire, RecordingObservation, self.access.clock())
        except ProductError:
            value = None
        with transaction(self.access.settings, write=True) as conn:
            row, record = self.owned(conn, session, wire.capture_id)
            if row["state"] not in store.TERMINAL and (row["stop_at"] is None) == (wire.sequence == 1):
                self.apply(conn, record, row, wire, value)
            current, _ = self.owned(conn, session, wire.capture_id)
            return self.authorized_view(conn, session, current)

    def apply(
        self,
        conn: sqlite3.Connection,
        record: BindingRecord,
        row: sqlite3.Row,
        wire: RecordingCommand,
        receipt: RecordingObservation | None,
    ) -> None:
        now = self.access.clock()
        dispatched = row["start_at"] if wire.sequence == 1 else row["stop_at"]
        previous = store.saved_receipt(row)
        if receipt is None or (
            not receipt.matches(wire)
            or (receipt.capture_id, receipt.command_id, receipt.sequence, receipt.binding_revision)
            != (
                wire.capture_id,
                wire.command_id,
                wire.sequence,
                wire.binding_revision,
            )
            or self.target(record, row["device_revision"]).model_dump()
            != wire.model_dump(
                include={
                    "device_id",
                    "binding_id",
                    "adapter_ref",
                    "protocol_version",
                    "media_version",
                    "binding_revision",
                    "expected_device_revision",
                }
            )
            or receipt.device_revision < row["device_revision"]
            or not store.instant(dispatched) <= receipt.observed_at <= now
        ):
            self.change(conn, row, "unknown", "unknown")
            return
        if previous and (
            receipt.observed_at < previous.observed_at or receipt.device_revision < previous.device_revision
        ):
            return
        if row["discarded"] and receipt.audio is not None:
            receipt = receipt.model_copy(update={"audio": None})
        if receipt.receipt_id is not None and receipt.physical_receipt:
            identifier = str(receipt.receipt_id)
            payload = receipt.model_dump_json(by_alias=True)
            saved = conn.execute(
                "SELECT capture_id,receipt_json FROM product_device_capture_receipts "
                "WHERE binding_id=? AND receipt_id=?",
                (row["binding_id"], identifier),
            ).fetchone()
            if saved is not None and (saved["capture_id"], saved["receipt_json"]) != (row["capture_id"], payload):
                self.change(conn, row, "unknown", "unknown")
                return
            conn.execute(
                "INSERT OR IGNORE INTO product_device_capture_receipts VALUES (?,?,?,?)",
                (row["binding_id"], identifier, row["capture_id"], payload),
            )
        if receipt.state == "stopped":
            if receipt.audio is not None:
                duration_limit = round((row["capture_deadline"] - row["start_at"]) * 1000)
                if (
                    row["max_chunk_bytes"] is None
                    or receipt.audio.duration_ms > duration_limit
                    or receipt.audio.expires_at > store.instant(row["audio_valid_until"])
                ):
                    receipt = receipt.model_copy(update={"audio": None})
            self.change(conn, row, "stopped", receipt.connection, receipt)
        elif (
            receipt.state == "recording"
            and wire.sequence == 1
            and receipt.connection == "connected"
            and receipt.observed_at <= store.instant(row["start_valid_until"])
            and now < store.instant(row["capture_deadline"])
        ):
            self.change(conn, row, "recording", receipt.connection, receipt)
        elif receipt.definitely_not_started:
            self.change(conn, row, "rejected", receipt.connection, receipt)
        else:
            self.change(conn, row, "unknown", receipt.connection)

    @staticmethod
    def change(
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        state: str,
        connection: str,
        receipt: RecordingObservation | None = None,
    ) -> None:
        payload = receipt.model_dump_json(by_alias=True) if receipt is not None else row["receipt_json"]
        if (row["state"], row["connection"], row["receipt_json"]) != (state, connection, payload):
            conn.execute(
                "UPDATE product_device_captures SET state=?,connection=?,receipt_json=?,revision=revision+1 "
                "WHERE capture_id=?",
                (state, connection, payload, row["capture_id"]),
            )
