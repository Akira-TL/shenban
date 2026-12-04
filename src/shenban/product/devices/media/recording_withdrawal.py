import sqlite3
from dataclasses import dataclass
from threading import Event
from typing import Literal
from uuid import UUID

from shenban.product.devices.media import recording_store as store
from shenban.product.devices.media.recording_contract import RecordingCommand, RecordingObservation
from shenban.product.devices.media.recording_service import DeviceRecordings
from shenban.product.devices.store import BindingRecord, audit_device, binding, binding_claimed, transaction
from shenban.product.errors import ProductError

POLL_BATCH = 6
StopReason = Literal["deletion", "withdrawal", "unbind"]
STOP_AUDIT_ACTIONS: dict[StopReason, tuple[str, str]] = {
    "deletion": ("device.capture_stopped_after_deletion", "device.capture_not_started_after_deletion"),
    "withdrawal": ("device.capture_stopped_after_withdrawal", "device.capture_not_started_after_withdrawal"),
    "unbind": ("device.capture_stopped_for_unbind", "device.capture_not_started_for_unbind"),
}
PENDING_RECORDINGS = (
    " FROM product_device_captures r JOIN product_children child ON child.child_id=r.child_id "
    "LEFT JOIN product_data_deletion_children d ON d.child_id=r.child_id "
    "LEFT JOIN product_data_deletion_jobs deletion ON deletion.job_id=d.job_id AND deletion.child_id=r.child_id "
    "AND deletion.status IN ('queued','failed','running') "
    "LEFT JOIN product_device_capture_consents a ON a.capture_id=r.capture_id AND d.child_id IS NULL "
    "AND a.family_id=child.owner_family_id AND a.data_origin=child.data_origin "
    "LEFT JOIN product_consents c ON c.consent_id=a.consent_id AND c.child_id=r.child_id "
    "AND c.guardian_id=a.guardian_id AND c.data_origin=a.data_origin "
    "AND c.purpose='service' AND c.revoked_at IS NOT NULL "
    "LEFT JOIN product_consent_jobs withdrawal ON withdrawal.consent_id=c.consent_id "
    "AND withdrawal.child_id=c.child_id AND withdrawal.actor_id=c.guardian_id "
    "LEFT JOIN product_device_bindings original_binding ON original_binding.binding_id=r.binding_id "
    "AND original_binding.device_id=r.device_id AND original_binding.child_id=r.child_id "
    "AND original_binding.revision=r.binding_revision AND original_binding.status='bound' "
    "LEFT JOIN product_device_operations unbind ON unbind.binding_id=original_binding.binding_id "
    "AND d.child_id IS NULL AND withdrawal.job_id IS NULL AND unbind.kind='unbind' AND unbind.status='queued' "
    "AND unbind.actor_id=(SELECT primary_guardian_id FROM product_families WHERE family_id=child.owner_family_id) "
    "AND CASE WHEN json_valid(unbind.details_json) THEN "
    "json_type(unbind.details_json,'$.unbindBindingRevision')='integer' "
    "AND json_extract(unbind.details_json,'$.unbindBindingRevision')=original_binding.revision ELSE 0 END "
    "WHERE (? OR child.data_origin='real') "
    "AND (deletion.job_id IS NOT NULL OR withdrawal.job_id IS NOT NULL OR unbind.operation_id IS NOT NULL) "
    "AND ((r.state IN ('starting','recording','stopping','unknown') AND r.start_at IS NOT NULL) "
    "OR (deletion.job_id IS NOT NULL AND r.state='reserved' AND r.start_at IS NULL)) "
)


@dataclass(frozen=True)
class WithdrawnRecording:
    row: sqlite3.Row
    device: BindingRecord
    guardian_id: str
    job_id: str
    reason: StopReason


class WithdrawnRecordingStops:
    def __init__(self, recordings: DeviceRecordings) -> None:
        self.recordings = recordings
        self.access, self.adapter = recordings.access, recordings.adapter
        self.allow_synthetic = self.access.settings.allow_synthetic_data and self.adapter.config.allow_synthetic

    def pending(self, after: str) -> tuple[UUID, ...]:
        with transaction(self.access.settings) as conn:
            rows = conn.execute(
                "SELECT r.capture_id" + PENDING_RECORDINGS + "AND r.capture_id>? ORDER BY r.capture_id LIMIT ?",
                (self.allow_synthetic, after, POLL_BATCH),
            ).fetchall()
        return tuple(UUID(row[0]) for row in rows)

    def original(self, conn: sqlite3.Connection, capture: UUID) -> WithdrawnRecording | None:
        row = conn.execute(
            "SELECT r.*,COALESCE(deletion.actor_id,withdrawal.actor_id,unbind.actor_id) AS approved_guardian,"
            "COALESCE(deletion.job_id,withdrawal.job_id,unbind.operation_id) AS stop_job,"
            "CASE WHEN deletion.job_id IS NOT NULL THEN 'deletion' "
            "WHEN withdrawal.job_id IS NOT NULL THEN 'withdrawal' ELSE 'unbind' END AS stop_reason"
            + PENDING_RECORDINGS
            + "AND r.capture_id=?",
            (self.allow_synthetic, str(capture)),
        ).fetchone()
        if row is None:
            return None
        device = binding(conn, UUID(row["binding_id"]))
        if (
            (str(device.view.binding_id), str(device.view.child_id), str(device.view.device_id), device.view.revision)
            != (row["binding_id"], row["child_id"], row["device_id"], row["binding_revision"])
            or str(device.view.guardian_id) != row["approved_guardian"]
            or device.view.status != "bound"
            or binding_claimed(conn, device.view.device_id)
        ):
            return None
        return WithdrawnRecording(row, device, row["approved_guardian"], row["stop_job"], row["stop_reason"])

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
                or (current.job_id, current.guardian_id, current.reason)
                != (previous.job_id, previous.guardian_id, previous.reason)
                or current.device.view != previous.device.view
                or current.device.adapter_ref != previous.device.adapter_ref
            ):
                return True
            self.recordings.apply(conn, current.device, current.row, wire, receipt)
            updated = store.get(conn, wire.capture_id)
            if updated is None or updated["state"] not in ("stopped", "rejected"):
                return False
            stopped, not_started = STOP_AUDIT_ACTIONS[current.reason]
            audit_device(
                conn,
                current.guardian_id,
                current.device.view.child_id,
                wire.capture_id,
                stopped if updated["state"] == "stopped" else not_started,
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
            if (
                work.row["start_at"] is not None
                and not self.adapter.approved_capabilities(work.device.view, now).stop_recording
            ):
                return
            discard = work.reason != "unbind" or work.row["stop_at"] is None
            wire = self.recordings.prepare_stop(conn, work.row, work.device, discard, work.guardian_id, work.job_id)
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
