import sqlite3
from dataclasses import dataclass
from threading import Event
from uuid import UUID

from shenban.product.devices.media import recording_store as store
from shenban.product.devices.media.recording_contract import RecordingCommand, RecordingObservation
from shenban.product.devices.media.recording_service import DeviceRecordings
from shenban.product.devices.store import BindingRecord, audit_device, binding, binding_claimed, transaction
from shenban.product.errors import ProductError

POLL_BATCH = 6
WITHDRAWN_RECORDINGS = (
    " FROM product_device_captures r JOIN product_device_capture_consents a USING(capture_id) "
    "JOIN product_children child ON child.child_id=r.child_id AND child.owner_family_id=a.family_id "
    "AND child.data_origin=a.data_origin "
    "JOIN product_consents c ON c.consent_id=a.consent_id AND c.child_id=r.child_id "
    "AND c.guardian_id=a.guardian_id AND c.data_origin=a.data_origin "
    "JOIN product_consent_jobs j ON j.consent_id=c.consent_id AND j.child_id=c.child_id AND j.actor_id=c.guardian_id "
    "WHERE r.state IN ('starting','recording','stopping','unknown') AND r.start_at IS NOT NULL "
    "AND c.purpose='service' AND c.revoked_at IS NOT NULL AND (? OR a.data_origin='real') "
)


@dataclass(frozen=True)
class WithdrawnRecording:
    row: sqlite3.Row
    device: BindingRecord
    guardian_id: str
    job_id: str


class WithdrawnRecordingStops:
    def __init__(self, recordings: DeviceRecordings) -> None:
        self.recordings = recordings
        self.access, self.adapter = recordings.access, recordings.adapter
        self.allow_synthetic = self.access.settings.allow_synthetic_data and self.adapter.config.allow_synthetic

    def pending(self, after: str) -> tuple[UUID, ...]:
        with transaction(self.access.settings) as conn:
            rows = conn.execute(
                "SELECT r.capture_id" + WITHDRAWN_RECORDINGS + "AND r.capture_id>? ORDER BY r.capture_id LIMIT ?",
                (self.allow_synthetic, after, POLL_BATCH),
            ).fetchall()
        return tuple(UUID(row[0]) for row in rows)

    def original(self, conn: sqlite3.Connection, capture: UUID) -> WithdrawnRecording | None:
        row = conn.execute(
            "SELECT r.*,a.guardian_id AS approved_guardian,j.job_id AS withdrawal_job"
            + WITHDRAWN_RECORDINGS
            + "AND r.capture_id=?",
            (self.allow_synthetic, str(capture)),
        ).fetchone()
        if row is None:
            return None
        device = binding(conn, UUID(row["binding_id"]))
        if (
            (str(device.view.child_id), str(device.view.device_id), device.view.revision)
            != (row["child_id"], row["device_id"], row["binding_revision"])
            or str(device.view.guardian_id) != row["approved_guardian"]
            or device.view.status != "bound"
            or binding_claimed(conn, device.view.device_id)
        ):
            return None
        return WithdrawnRecording(row, device, row["approved_guardian"], row["withdrawal_job"])

    def exchange(self, previous: WithdrawnRecording, wire: RecordingCommand, operation: str) -> bool:
        try:
            receipt = self.adapter.call(operation, wire, RecordingObservation, self.access.clock())
        except ProductError:
            receipt = None
        if wire.sequence == 1 and (receipt is None or not receipt.definitely_not_started):
            return False
        with transaction(self.access.settings, write=True) as conn:
            current = self.original(conn, wire.capture_id)
            if (
                current is None
                or current.job_id != previous.job_id
                or current.device.view != previous.device.view
                or current.device.adapter_ref != previous.device.adapter_ref
            ):
                return True
            self.recordings.apply(conn, current.device, current.row, wire, receipt)
            updated = store.get(conn, wire.capture_id)
            if updated is None or updated["state"] not in ("stopped", "rejected"):
                return False
            action = (
                "device.capture_stopped_after_withdrawal"
                if updated["state"] == "stopped"
                else "device.capture_not_started_after_withdrawal"
            )
            audit_device(
                conn,
                current.guardian_id,
                current.device.view.child_id,
                wire.capture_id,
                action,
                updated["revision"],
                ("state",),
                current.job_id,
                self.access.clock(),
            )
            return True

    def advance(self, identifier: UUID) -> None:
        with transaction(self.access.settings, write=True) as conn:
            work = self.original(conn, identifier)
            if work is None:
                return
            now = self.access.clock()
            if not self.adapter.approved_capabilities(work.device.view, now).stop_recording:
                return
            wire = self.recordings.prepare_stop(conn, work.row, work.device, True, work.guardian_id, work.job_id)
        if wire is None:
            return
        if work.row["stop_at"] is not None:
            query = RecordingCommand.model_validate(wire.model_dump(exclude={"discard"}))
            if self.exchange(work, query, "media/recording/status"):
                return
        if self.exchange(work, wire, "media/recording/stop"):
            return
        start_valid_until = work.row["start_valid_until"]
        if start_valid_until is not None and self.access.clock().timestamp() >= start_valid_until:
            started = RecordingCommand(
                **self.recordings.target(work.device, work.row["device_revision"]).model_dump(),
                capture_id=identifier,
                command_id=store.command_id(identifier, "start"),
                action="start",
                sequence=1,
            )
            self.exchange(work, started, "media/recording/status")

    def maintain(self, stop: Event) -> None:
        after = ""
        while not stop.is_set():
            try:
                items = self.pending(after)
                after = str(items[-1]) if len(items) == POLL_BATCH else ""
                for identifier in items:
                    if stop.is_set():
                        return
                    try:
                        self.advance(identifier)
                    except (ProductError, ValueError):
                        continue
            except (ProductError, ValueError):
                after = ""
            stop.wait(2)
