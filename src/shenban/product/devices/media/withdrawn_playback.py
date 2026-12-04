import sqlite3
from dataclasses import dataclass, replace
from datetime import timedelta
from threading import Event
from uuid import UUID, uuid5

from shenban.product.devices.action_store import in_progress
from shenban.product.devices.adapter import Observation
from shenban.product.devices.bindings import DeviceBindings, read_media_receipt
from shenban.product.devices.media import store
from shenban.product.devices.media.erasure import ERASURE_MATCH
from shenban.product.devices.media.playback import PlaybackCommand, PlaybackResult, PlaybackTarget, ReadPlayback
from shenban.product.devices.models import Telemetry
from shenban.product.devices.store import BindingRecord, binding, binding_claimed, save_binding, transaction
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.playback.models import DeviceReceiptReference, PlaybackAttempt, PlaybackEvent
from shenban.product.expression_sessions.playback.service import ACTIVE, PlaybackService

STOP_VALIDITY = timedelta(seconds=20)
POLL_BATCH = 6
PLAYBACKS_TO_STOP = (
    " FROM product_device_playbacks d JOIN product_playback_attempts p USING(playback_id) "
    "JOIN product_expression_sessions s ON s.session_id=p.session_id AND s.actor_id=p.actor_id "
    "JOIN product_children child ON child.child_id=s.child_id AND child.owner_family_id=s.family_id "
    "AND child.data_origin=s.data_origin "
    "LEFT JOIN product_data_deletion_jobs deletion ON deletion.child_id=s.child_id "
    "AND deletion.actor_id=s.guardian_id AND deletion.status IN ('queued','failed','running') "
    f"AND {ERASURE_MATCH} "
    "LEFT JOIN product_voice_profiles v ON deletion.job_id IS NULL AND v.child_id=s.child_id "
    "AND v.voice_id=json_extract(p.snapshot_json,'$.voiceId') "
    "AND v.version_id=json_extract(p.snapshot_json,'$.voiceVersionId') "
    "LEFT JOIN product_consents c ON deletion.job_id IS NULL AND c.revoked_at IS NOT NULL "
    "AND c.child_id=s.child_id AND c.guardian_id=s.guardian_id AND c.data_origin=s.data_origin "
    "AND ((c.purpose='service' AND c.consent_id=s.service_consent_id) "
    "OR (c.purpose='voice_synthesis' AND c.consent_id=v.consent_id)) "
    "LEFT JOIN product_consent_jobs j ON j.consent_id=c.consent_id "
    "AND j.child_id=c.child_id AND j.actor_id=c.guardian_id "
    "LEFT JOIN product_device_bindings b ON b.binding_id=d.binding_id AND b.device_id=d.device_id "
    "AND b.child_id=s.child_id AND b.status='bound' "
    "LEFT JOIN product_device_operations u ON u.binding_id=b.binding_id AND u.actor_id=s.guardian_id "
    "AND u.kind='unbind' AND u.status='queued' "
    "AND CASE WHEN json_valid(u.details_json) THEN json_type(u.details_json,'$.unbindBindingRevision')='integer' "
    "AND json_extract(u.details_json,'$.unbindBindingRevision')=b.revision ELSE 0 END "
    "WHERE d.active=1 AND d.start_dispatched=1 "
    "AND (deletion.job_id IS NOT NULL OR j.job_id IS NOT NULL OR u.operation_id IS NOT NULL) "
    "AND (? OR s.data_origin='real') "
)


@dataclass(frozen=True)
class WithdrawnPlayback:
    attempt: PlaybackAttempt
    run: store.Transfer
    device: BindingRecord
    guardian_id: str
    request_id: str
    stop_scope: str
    unbind_operation_id: UUID | None = None

    def stop_id(self, sequence: int) -> UUID:
        return uuid5(self.attempt.playback_id, f"{self.stop_scope}:{sequence}")

    def target(self, telemetry: Telemetry) -> PlaybackTarget:
        return PlaybackTarget(
            **self.device.target().model_dump(),
            playback_id=self.attempt.playback_id,
            binding_revision=self.device.view.revision,
            expected_device_revision=telemetry.device_revision,
        )

    def same_binding(self, other: "WithdrawnPlayback") -> bool:
        return self.device.view == other.device.view and self.device.adapter_ref == other.device.adapter_ref


class WithdrawnPlaybackStops:
    def __init__(self, playback: PlaybackService, bindings: DeviceBindings) -> None:
        self.playback = playback
        self.access, self.adapter = bindings.access, bindings.adapter
        self.allow_synthetic = self.access.settings.allow_synthetic_data and self.adapter.config.allow_synthetic

    def pending(self, after: str) -> tuple[UUID, ...]:
        with transaction(self.access.settings) as connection:
            rows = connection.execute(
                "SELECT DISTINCT d.playback_id"
                + PLAYBACKS_TO_STOP
                + "AND d.playback_id>? ORDER BY d.playback_id LIMIT ?",
                (self.allow_synthetic, after, POLL_BATCH),
            ).fetchall()
        return tuple(UUID(row[0]) for row in rows)

    def owned(self, connection: sqlite3.Connection, identifier: UUID) -> WithdrawnPlayback | None:
        row = connection.execute(
            "SELECT p.snapshot_json,s.session_id,s.child_id,s.guardian_id,"
            "COALESCE(deletion.job_id,j.job_id,u.operation_id),"
            "CASE WHEN deletion.job_id IS NOT NULL THEN 'deletion:' || deletion.job_id "
            "WHEN j.job_id IS NOT NULL THEN c.purpose || '-withdrawal:' || c.consent_id "
            "ELSE 'unbind:' || u.operation_id END,u.operation_id,b.revision"
            + PLAYBACKS_TO_STOP
            + "AND d.playback_id=? ORDER BY (c.purpose='service') DESC LIMIT 1",
            (self.allow_synthetic, str(identifier)),
        ).fetchone()
        if row is None:
            return None
        attempt = PlaybackAttempt.model_validate_json(row[0])
        run = store.transfer(connection, identifier)
        device = binding(connection, run.binding_id)
        if (
            (attempt.playback_id, str(attempt.session_id), str(attempt.child_id)) != (identifier, row[1], row[2])
            or attempt.target != "device"
            or attempt.device_id != run.device_id
            or attempt.status not in ACTIVE
            or device.view.binding_id != run.binding_id
            or device.view.child_id != attempt.child_id
            or device.view.device_id != run.device_id
            or str(device.view.guardian_id) != row[3]
            or device.view.status != "bound"
            or (row[6] is not None and device.view.revision != row[7])
            or binding_claimed(connection, run.device_id)
        ):
            return None
        return WithdrawnPlayback(
            attempt,
            run,
            device,
            guardian_id=row[3],
            request_id=row[4],
            stop_scope=row[5],
            unbind_operation_id=UUID(row[6]) if row[6] is not None else None,
        )

    @staticmethod
    def current_stop(connection: sqlite3.Connection, work: WithdrawnPlayback) -> store.Command | None:
        item = store.command(connection, work.run.playback_id, work.run.command_id)
        if item is not None and item.action == "stop" and item.command_id == work.stop_id(item.sequence):
            return item
        return None

    def observe(self, work: WithdrawnPlayback) -> Telemetry | None:
        now = self.access.clock()
        if not self.adapter.approved_capabilities(work.device.view, now).playback:
            return None
        target = work.device.target()
        reply = self.adapter.call("devices/telemetry", target, Observation, now)
        if (reply.binding_id, reply.device_id, reply.protocol_version) != (
            target.binding_id,
            target.device_id,
            target.protocol_version,
        ):
            return None
        return reply.telemetry if self.adapter.live(reply.telemetry, self.access.clock()) == "connected" else None

    def claim(self, work: WithdrawnPlayback, telemetry: Telemetry) -> tuple[WithdrawnPlayback, PlaybackCommand] | None:
        with transaction(self.access.settings, write=True) as connection:
            latest = self.owned(connection, work.attempt.playback_id)
            if latest is None or not work.same_binding(latest):
                return None
            now = self.access.clock()
            item = self.current_stop(connection, latest)
            if item is not None and item.valid_until is not None and now.timestamp() < item.valid_until:
                return None
            operation = in_progress(connection, latest.run.binding_id)
            if latest.unbind_operation_id is not None:
                if (
                    operation is None
                    or operation.view.kind != "unbind"
                    or operation.view.status != "queued"
                    or operation.view.operation_id != latest.unbind_operation_id
                    or operation.binding_id != latest.run.binding_id
                    or operation.actor_id != latest.guardian_id
                    or connection.execute(
                        "SELECT 1 FROM product_device_operations WHERE binding_id=? "
                        "AND kind<>'command' AND status='recovery_required' LIMIT 1",
                        (str(latest.run.binding_id),),
                    ).fetchone()
                    is not None
                ):
                    return None
            elif operation is not None and operation.view.kind != "command":
                return None
            previous = latest.device.telemetry
            if previous is not None and (
                previous.observed_at > telemetry.observed_at or previous.device_revision > telemetry.device_revision
            ):
                return None
            if self.adapter.live(telemetry, now) != "connected":
                return None
            valid_until = min(now + STOP_VALIDITY, self.adapter.require_policy(now).valid_until)
            sequence = latest.run.sequence + 1
            request = PlaybackCommand(
                **latest.target(telemetry).model_dump(),
                command_id=latest.stop_id(sequence),
                sequence=sequence,
                action="stop",
                valid_until=valid_until,
                confirmed_revision=latest.attempt.confirmed_revision,
                voice_id=latest.attempt.voice_id,
                voice_version=latest.attempt.voice_version_id,
            )
            save_binding(connection, replace(latest.device, telemetry=telemetry), latest.device)
            connection.execute(
                "INSERT INTO product_device_playback_commands (playback_id,command_id,action,expected_revision,"
                "sequence,state,request_id,created_at,dispatched_at,valid_until) "
                "VALUES (?,?,'stop',?,?,'sent',?,?,?,?)",
                (
                    str(request.playback_id),
                    str(request.command_id),
                    latest.attempt.revision,
                    sequence,
                    latest.request_id,
                    now.timestamp(),
                    now.timestamp(),
                    valid_until.timestamp(),
                ),
            )
            connection.execute(
                "UPDATE product_device_playbacks SET command_id=?,sequence=?,delivery='unknown' WHERE playback_id=?",
                (str(request.command_id), sequence, str(request.playback_id)),
            )
            return latest, request

    def confirm(self, work: WithdrawnPlayback, query: ReadPlayback | PlaybackCommand, result: PlaybackResult) -> bool:
        if not result.matches(query) or (result.playback_id, result.command_id, result.sequence) != (
            query.playback_id,
            query.command_id,
            query.sequence,
        ):
            return False
        for event in result.events:
            if event.event_type != "stopped" or event.resource_id != query.playback_id or event.position_ms is None:
                continue
            proof = read_media_receipt(self.adapter, work.device.target(), event, self.access.clock)
            body = PlaybackEvent(
                event_id=event.event_id,
                type="stopped",
                position_ms=event.position_ms,
                device_receipt=DeviceReceiptReference(receipt_ref=event.receipt_ref),
            )
            with transaction(self.access.settings, write=True) as connection:
                latest = self.owned(connection, query.playback_id)
                if latest is None or not work.same_binding(latest):
                    return False
                item = self.current_stop(connection, latest)
                if item is None or item.command_id != query.command_id or item.dispatched_at is None:
                    return False
                observed = proof.observed_at.timestamp()
                previous = connection.execute(
                    "SELECT max(observed_at) FROM product_device_playback_receipts WHERE playback_id=?",
                    (str(query.playback_id),),
                ).fetchone()[0]
                if observed < item.dispatched_at or (previous is not None and observed < previous):
                    continue
                updated = self.playback.record_event(
                    connection, latest.attempt, latest.guardian_id, body, latest.request_id, proof.observed_at
                )
                store.save_receipt(connection, proof, updated.revision)
                store.set_command(connection, latest.run, item, "confirmed")
                store.set_delivery(connection, latest.run, "confirmed", observed=result.connection, active=False)
                return True
        return False

    def advance(self, identifier: UUID) -> None:
        with transaction(self.access.settings) as connection:
            work = self.owned(connection, identifier)
            if work is None:
                return
            item = self.current_stop(connection, work)
        if item is not None and work.device.telemetry is not None:
            query = ReadPlayback(
                **work.target(work.device.telemetry).model_dump(), command_id=item.command_id, sequence=item.sequence
            )
            try:
                result = self.adapter.call("media/playback/status", query, PlaybackResult, self.access.clock())
                if self.confirm(work, query, result):
                    return
            except ProductError:
                pass
            if item.valid_until is not None and self.access.clock().timestamp() < item.valid_until:
                return
        telemetry = self.observe(work)
        claimed = self.claim(work, telemetry) if telemetry is not None else None
        if claimed is not None:
            current, request = claimed
            result = self.adapter.call("media/playback/command", request, PlaybackResult, self.access.clock())
            self.confirm(current, request, result)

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
