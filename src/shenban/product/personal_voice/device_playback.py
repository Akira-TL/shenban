import base64
import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

from shenban.product.database import connect
from shenban.product.devices.action_store import ensure_idle
from shenban.product.devices.bindings import DeviceBindings, MediaReceiptInput, verify_media_receipt
from shenban.product.devices.media import store
from shenban.product.devices.media.playback import (
    PlaybackCommand,
    PlaybackContract,
    PlaybackResult,
    PlaybackTarget,
    ReadPlayback,
    StageAudio,
    StagedAudio,
)
from shenban.product.devices.store import BindingRecord, transaction
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.playback.device import DeviceCommand, DevicePlaybackView, not_configured
from shenban.product.expression_sessions.playback.models import (
    DeviceReceiptReference,
    EventType,
    PlaybackAttempt,
    PlaybackEvent,
    PlaybackInput,
)
from shenban.product.expression_sessions.playback.service import ACTIVE, PlaybackService, strict_confirmation
from shenban.product.identity.models import ActiveSession

RESERVATION = timedelta(seconds=45)
PREPARATION = timedelta(seconds=120)
CONTROL_VALIDITY = timedelta(seconds=20)
ACK_TIMEOUT = timedelta(seconds=5)
EXPECTED_EVENT: dict[str, EventType] = {"start": "started", "pause": "paused", "resume": "resumed", "stop": "stopped"}


def unconfirmed() -> ProductError:
    return ProductError(409, "DEVICE_RECEIPT_UNCONFIRMED", "当前没有可核验的设备播放回执。")


def state_error(message: str) -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", message)


@dataclass(frozen=True)
class PlaybackDeviceState:
    target: PlaybackTarget
    firmware_version_id: str | None


class DevicePlayback:
    def __init__(self, playback: PlaybackService, bindings: DeviceBindings) -> None:
        self.playback, self.bindings = playback, bindings
        self.access, self.adapter = bindings.access, bindings.adapter
        with connect(self.access.settings) as connection:
            connection.executescript(store.SCHEMA)

    def local_target(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        binding: UUID,
        child: UUID,
        device: UUID,
        *,
        idle: bool = True,
    ) -> BindingRecord:
        record, scope = self.bindings.authority.for_binding(connection, session, binding)
        if record.view.child_id != child or record.view.device_id != device or record.view.status != "bound":
            raise store.missing()
        now = self.access.clock()
        self.bindings.authority.enable(connection, scope, now)
        if not self.adapter.approved_capabilities(record.view, now).playback:
            raise ProductError(409, "DEVICE_CAPABILITY_UNAVAILABLE", "该绑定没有获准的设备播报能力。")
        if idle:
            ensure_idle(connection, record)
        return record

    def owned(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
    ) -> tuple[PlaybackAttempt, store.Transfer]:
        attempt = self.playback.owned_record(connection, session, identifier)
        self.playback.require_target(attempt, "device")
        run = store.transfer(connection, identifier)
        if attempt.device_id != run.device_id:
            raise store.missing()
        return attempt, run

    def reserve(
        self,
        session: ActiveSession,
        expression: UUID,
        body: PlaybackInput,
        key: UUID,
        request_id: str,
    ) -> DevicePlaybackView:
        if body.target != "device" or body.device_id is None:
            raise store.missing()
        with transaction(self.access.settings) as connection:
            current = self.playback.expressions.owned(connection, session, expression)
            strict_confirmation(current, body.confirmed_revision)
            self.playback.require_voice(connection, session, current, body.voice_id, body.voice_version)
        record = self.bindings.by_device(session, body.device_id)
        with transaction(self.access.settings, write=True) as connection:
            current = self.playback.expressions.owned(connection, session, expression)
            strict_confirmation(current, body.confirmed_revision)
            self.playback.require_voice(connection, session, current, body.voice_id, body.voice_version)
            target = self.local_target(connection, session, record.view.binding_id, current.child_id, body.device_id)
            attempt = self.playback.reserve(connection, current, body, key, request_id)
            existing = connection.execute(
                "SELECT 1 FROM product_device_playbacks WHERE playback_id=?",
                (str(attempt.playback_id),),
            ).fetchone()
            if existing is None:
                now = self.access.clock()
                store.expire_reservations(connection, record.view.binding_id, now.timestamp())
                busy = connection.execute(
                    "SELECT 1 FROM product_device_playbacks WHERE binding_id=? AND active=1",
                    (str(target.view.binding_id),),
                ).fetchone()
                if busy is not None:
                    raise ProductError(409, "DEVICE_PLAYBACK_BUSY", "设备上已有播报请求，请先停止或核对原回执。")
                expires = min(now + RESERVATION, session.expires_at)
                connection.execute(
                    "INSERT INTO product_device_playbacks "
                    "(playback_id,binding_id,device_id,active,expires_at,delivery,connection) "
                    "VALUES (?,?,?,1,?,'reserved','unknown')",
                    (str(attempt.playback_id), str(target.view.binding_id), str(body.device_id), expires.timestamp()),
                )
            return store.view(connection, attempt)

    def queue(
        self,
        session: ActiveSession,
        identifier: UUID,
        body: DeviceCommand,
        request_id: str,
    ) -> tuple[DevicePlaybackView, bool]:
        with transaction(self.access.settings, write=True) as connection:
            attempt, run = self.owned(connection, session, identifier)
            previous = store.command(connection, identifier, body.command_id)
            if previous is not None:
                if (previous.action, previous.expected_revision) != (body.action, body.expected_revision):
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该指令编号已用于不同的播放操作。")
                return store.view(connection, attempt), previous.state == "queued" and run.command_id == body.command_id
            if body.expected_revision != attempt.revision and (
                body.action != "stop" or body.expected_revision > attempt.revision
            ):
                raise ProductError(
                    409, "REVISION_CONFLICT", "播报状态已变化，请读取当前回执。", current_revision=attempt.revision
                )
            now = self.access.clock()
            if not run.active or attempt.status not in ACTIVE:
                raise state_error("这次播报已经结束。")
            if body.action != "stop" and not run.start_dispatched and now.timestamp() >= run.expires_at:
                raise ProductError(410, "RESOURCE_EXPIRED", "外接播报申请已到期，请重新发起。")
            latest = store.command(connection, identifier, run.command_id)
            if body.action in ("pause", "resume"):
                required = "playing" if body.action == "pause" else "paused"
                if (
                    attempt.status != required
                    or run.connection != "connected"
                    or run.interrupted
                    or (latest is not None and latest.state not in ("confirmed", "rejected"))
                ):
                    raise state_error("请先核对设备连接和上一条播放回执。")
            elif body.action == "start" and run.delivery != "reserved":
                raise state_error("这次播报已经申请过启动，请读取原回执。")
            if (
                body.action == "stop"
                and latest is not None
                and latest.action == "stop"
                and latest.state in ("queued", "working", "sent")
                and now.timestamp() - latest.created_at < CONTROL_VALIDITY.total_seconds()
            ):
                return store.view(connection, attempt), False
            local_cancel = body.action == "stop" and not run.start_dispatched
            if not local_cancel:
                self.local_target(connection, session, run.binding_id, attempt.child_id, run.device_id)
            if body.action in ("start", "resume"):
                _, current, _ = self.playback.owned(connection, session, identifier)
                self.playback.require_attempt_voice(connection, session, current, attempt)
            state = "cancelled" if local_cancel else "queued"
            delivery = "cancelled" if local_cancel else "preparing" if body.action == "start" else "awaiting_receipt"
            expires = (
                min(now + PREPARATION, session.expires_at).timestamp() if body.action == "start" else run.expires_at
            )
            if latest is not None and latest.state in ("queued", "working") and not run.start_dispatched:
                store.set_command(connection, run, latest, "cancelled")
            connection.execute(
                "INSERT INTO product_device_playback_commands (playback_id,command_id,action,expected_revision,"
                "sequence,state,request_id,created_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    str(identifier),
                    str(body.command_id),
                    body.action,
                    body.expected_revision,
                    run.sequence + 1,
                    state,
                    request_id,
                    now.timestamp(),
                ),
            )
            connection.execute(
                "UPDATE product_device_playbacks SET command_id=?,sequence=sequence+1,active=?,delivery=?,expires_at=? "
                "WHERE playback_id=?",
                (str(body.command_id), int(not local_cancel), delivery, expires, str(identifier)),
            )
            return store.view(connection, attempt), not local_cancel

    def claim(self, session: ActiveSession, identifier: UUID, command_id: UUID) -> store.Command | None:
        with transaction(self.access.settings, write=True) as connection:
            _, run = self.owned(connection, session, identifier)
            item = store.command(connection, identifier, command_id)
            if not run.active or run.command_id != command_id or item is None or item.state != "queued":
                return None
            store.set_command(connection, run, item, "working")
            return item

    def checked(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
        item: store.Command,
    ) -> tuple[PlaybackAttempt, store.Transfer, BindingRecord]:
        attempt, run = self.owned(connection, session, identifier)
        if not run.active or run.command_id != item.command_id or attempt.status not in ACTIVE:
            raise state_error("这条播报指令已取消或被更新。")
        now = self.access.clock().timestamp()
        expiry = run.expires_at if item.action == "start" else item.created_at + CONTROL_VALIDITY.total_seconds()
        if expiry <= now:
            raise ProductError(410, "RESOURCE_EXPIRED", "外接播报指令已到期。")
        record = self.local_target(connection, session, run.binding_id, attempt.child_id, run.device_id)
        if item.action in ("start", "resume"):
            _, current, _ = self.playback.owned(connection, session, identifier)
            self.playback.require_attempt_voice(connection, session, current, attempt)
        return attempt, run, record

    def live_target(
        self,
        session: ActiveSession,
        identifier: UUID,
        item: store.Command,
        *,
        expected: PlaybackDeviceState | None = None,
    ) -> PlaybackDeviceState:
        with transaction(self.access.settings) as connection:
            attempt, run, record = self.checked(connection, session, identifier, item)
            if expected is not None and self.device_state(record, identifier) != expected:
                raise unconfirmed()
        confirmed = self.bindings.require_media(session, attempt.child_id, run.device_id, "playback")
        with transaction(self.access.settings) as connection:
            _, _, record = self.checked(connection, session, identifier, item)
            if record.target() != confirmed:
                raise not_configured()
            current = self.device_state(record, identifier)
            if expected is not None and current != expected:
                raise unconfirmed()
            return current

    @classmethod
    def device_state(cls, record: BindingRecord, identifier: UUID) -> PlaybackDeviceState:
        telemetry = record.telemetry
        if telemetry is None or telemetry.connection != "connected":
            raise unconfirmed()
        return PlaybackDeviceState(cls.target(record, identifier), telemetry.firmware_version_id)

    @staticmethod
    def target(record: BindingRecord, identifier: UUID) -> PlaybackTarget:
        if record.telemetry is None:
            raise unconfirmed()
        return PlaybackTarget(
            **record.target().model_dump(),
            playback_id=identifier,
            binding_revision=record.view.revision,
            expected_device_revision=record.telemetry.device_revision,
        )

    def stage(
        self,
        session: ActiveSession,
        identifier: UUID,
        item: store.Command,
    ) -> tuple[str, int, PlaybackDeviceState]:
        initial = self.live_target(session, identifier, item)
        target = initial.target
        contract = self.adapter.call("media/capabilities", target, PlaybackContract, self.access.clock())
        if not contract.matches(target):
            raise not_configured()
        rendered = self.playback.render(session, identifier, "device")
        payload = rendered.payload
        digest = hashlib.sha256(payload).hexdigest()
        self.live_target(session, identifier, item, expected=initial)
        for offset in range(0, len(payload), contract.max_chunk_bytes):
            with transaction(self.access.settings) as connection:
                _, run, record = self.checked(connection, session, identifier, item)
                if record.telemetry is None or self.device_state(record, identifier) != initial:
                    raise unconfirmed()
                renew = self.adapter.live(record.telemetry, self.access.clock()) != "connected"
                valid_until = min(
                    datetime.fromtimestamp(run.expires_at, UTC),
                    self.adapter.require_policy(self.access.clock()).valid_until,
                )
            if renew:
                self.live_target(session, identifier, item, expected=initial)
            chunk = payload[offset : offset + contract.max_chunk_bytes]
            body = StageAudio(
                **target.model_dump(),
                sha256=digest,
                byte_size=len(payload),
                offset=offset,
                body_base64=base64.b64encode(chunk).decode("ascii"),
                valid_until=valid_until,
            )
            response = self.adapter.call("media/playback/stage", body, StagedAudio, self.access.clock())
            if (
                not response.matches(target)
                or not response.stored
                or (response.playback_id, response.sha256, response.offset, response.stored_bytes)
                != (
                    identifier,
                    digest,
                    offset,
                    len(chunk),
                )
            ):
                raise unconfirmed()
        return digest, len(payload), initial

    def dispatch(self, session: ActiveSession, identifier: UUID, command_id: UUID) -> None:
        try:
            item = self.claim(session, identifier, command_id)
        except ProductError:
            return
        if item is None:
            return
        sent = False
        try:
            staged = self.stage(session, identifier, item) if item.action == "start" else None
            observed = self.live_target(session, identifier, item, expected=staged[2] if staged is not None else None)
            target = observed.target
            with transaction(self.access.settings, write=True) as connection:
                attempt, run, record = self.checked(connection, session, identifier, item)
                now = self.access.clock()
                if (
                    record.telemetry is None
                    or self.adapter.live(record.telemetry, now) != "connected"
                    or self.device_state(record, identifier) != observed
                ):
                    raise unconfirmed()
                valid_until = min(
                    now + CONTROL_VALIDITY, session.expires_at, self.adapter.require_policy(now).valid_until
                )
                if item.action == "start":
                    valid_until = min(valid_until, datetime.fromtimestamp(run.expires_at, UTC))
                    connection.execute(
                        "UPDATE product_device_playbacks SET start_dispatched=1 WHERE playback_id=?",
                        (str(identifier),),
                    )
                request = PlaybackCommand(
                    **target.model_dump(),
                    command_id=item.command_id,
                    sequence=item.sequence,
                    action=item.action,
                    valid_until=valid_until,
                    confirmed_revision=attempt.confirmed_revision,
                    voice_id=attempt.voice_id,
                    voice_version=attempt.voice_version_id,
                    sha256=staged[0] if staged else None,
                    byte_size=staged[1] if staged else None,
                )
                if valid_until <= now:
                    raise unconfirmed()
                connection.execute(
                    "UPDATE product_device_playback_commands SET state='sent',dispatched_at=?,valid_until=? "
                    "WHERE playback_id=? AND command_id=?",
                    (now.timestamp(), valid_until.timestamp(), str(identifier), str(item.command_id)),
                )
                store.set_delivery(connection, run, "awaiting_receipt", observed="connected")
            sent = True
            result = self.adapter.call("media/playback/command", request, PlaybackResult, self.access.clock())
            self.apply_result(session, target, item, result)
        except ProductError:
            self.unknown(identifier, item, sent=sent)

    def unknown(self, identifier: UUID, item: store.Command, *, sent: bool) -> None:
        with transaction(self.access.settings, write=True) as connection:
            run = store.transfer(connection, identifier)
            if not run.active or run.command_id != item.command_id:
                return
            status = store.command(connection, identifier, item.command_id)
            if status is None or status.state in ("rejected", "cancelled"):
                return
            if status.state == "confirmed":
                store.set_delivery(
                    connection,
                    run,
                    "unknown",
                    observed="disconnected" if run.connection == "disconnected" else "unknown",
                )
                return
            if not sent and not run.start_dispatched:
                store.set_command(connection, run, item, "rejected")
                store.set_delivery(connection, run, "unavailable", observed="unknown", active=False)
            else:
                store.set_command(connection, run, item, "unknown")
                observed = "disconnected" if run.connection == "disconnected" else "unknown"
                store.set_delivery(connection, run, "unknown", observed=observed)

    def status(self, session: ActiveSession, identifier: UUID) -> DevicePlaybackView:
        with transaction(self.access.settings, write=True) as connection:
            attempt, run = self.owned(connection, session, identifier)
            store.expire_reservations(connection, run.binding_id, self.access.clock().timestamp())
            run = store.transfer(connection, identifier)
            item = store.command(connection, identifier, run.command_id)
            if not run.active or not run.start_dispatched or item is None:
                return store.view(connection, attempt)
            if item.state in ("queued", "working") and item.dispatched_at is None:
                if self.access.clock().timestamp() - item.created_at >= CONTROL_VALIDITY.total_seconds():
                    store.set_command(connection, run, item, "unknown")
                    store.set_delivery(connection, run, "unknown")
                return store.view(connection, attempt)
            last = connection.execute(
                "SELECT event_id FROM product_device_playback_receipts "
                "WHERE playback_id=? ORDER BY revision DESC LIMIT 1",
                (str(identifier),),
            ).fetchone()
        try:
            with transaction(self.access.settings) as connection:
                record = self.local_target(
                    connection, session, run.binding_id, attempt.child_id, run.device_id, idle=False
                )
                target = self.target(record, identifier)
            request = ReadPlayback(
                **target.model_dump(),
                command_id=item.command_id,
                sequence=item.sequence,
                after_event_id=UUID(last[0]) if last else None,
            )
            result = self.adapter.call("media/playback/status", request, PlaybackResult, self.access.clock())
            self.apply_result(session, target, item, result)
        except ProductError:
            self.unknown(identifier, item, sent=True)
        with transaction(self.access.settings) as connection:
            attempt, _ = self.owned(connection, session, identifier)
            return store.view(connection, attempt)

    def apply_result(
        self,
        session: ActiveSession,
        target: PlaybackTarget,
        item: store.Command,
        result: PlaybackResult,
    ) -> None:
        identifier = target.playback_id
        if not result.matches(target) or (result.playback_id, result.command_id, result.sequence) != (
            identifier,
            item.command_id,
            item.sequence,
        ):
            raise unconfirmed()
        for event in result.events:
            if event.resource_id != identifier or event.event_type == "recording_stopped" or event.position_ms is None:
                raise unconfirmed()
            body = PlaybackEvent(
                event_id=event.event_id,
                type=cast(EventType, event.event_type),
                position_ms=event.position_ms,
                device_receipt=DeviceReceiptReference(receipt_ref=event.receipt_ref),
            )
            self.event(session, identifier, body, item.request_id)
        with transaction(self.access.settings, write=True) as connection:
            attempt, run = self.owned(connection, session, identifier)
            if run.command_id != item.command_id or not run.active:
                return
            current = store.command(connection, identifier, item.command_id)
            if current is None:
                raise unconfirmed()
            if result.connection != "connected":
                observed = "disconnected" if run.connection == "disconnected" else result.connection
                store.set_delivery(connection, run, "unknown", observed=observed)
            elif run.interrupted and item.action != "stop":
                store.set_delivery(connection, run, "unknown", observed="connected")
            elif current.state == "confirmed":
                store.set_delivery(connection, run, "confirmed", observed="connected")
            elif result.delivery == "rejected" and result.definitely_not_applied:
                store.set_command(connection, run, item, "rejected")
                store.set_delivery(
                    connection,
                    run,
                    "unavailable" if item.action == "start" else "confirmed",
                    observed="connected",
                    active=item.action != "start",
                )
            elif result.delivery in ("unknown", "rejected") or (
                current.dispatched_at is not None
                and self.access.clock().timestamp() - current.dispatched_at >= ACK_TIMEOUT.total_seconds()
            ):
                store.set_command(connection, run, item, "unknown")
                store.set_delivery(connection, run, "unknown", observed="connected")
            elif attempt.status in ACTIVE and current.state not in ("queued", "working"):
                store.set_delivery(connection, run, "awaiting_receipt", observed="connected")

    def event(
        self,
        session: ActiveSession,
        identifier: UUID,
        body: PlaybackEvent,
        request_id: str,
    ) -> PlaybackAttempt:
        reference = body.device_receipt
        if reference is None:
            raise unconfirmed()
        with transaction(self.access.settings) as connection:
            attempt, run = self.owned(connection, session, identifier)
            if not run.start_dispatched:
                raise unconfirmed()
            self.local_target(connection, session, run.binding_id, attempt.child_id, run.device_id, idle=False)
        evidence = MediaReceiptInput(
            resource_id=identifier,
            event_id=body.event_id,
            event_type=body.type,
            position_ms=body.position_ms,
            receipt_ref=reference.receipt_ref,
        )
        confirmed = verify_media_receipt(self.bindings, session, attempt.child_id, run.binding_id, evidence)
        with transaction(self.access.settings, write=True) as connection:
            latest, link = self.owned(connection, session, identifier)
            binding = self.local_target(
                connection, session, link.binding_id, latest.child_id, link.device_id, idle=False
            )
            if not (
                binding.target().adapter_ref == confirmed.adapter_ref
                and binding.view.device_id == confirmed.device_id
                and binding.view.binding_id == confirmed.binding_id
                and binding.view.protocol_version == confirmed.protocol_version
                and confirmed.observed_at >= latest.created_at
            ):
                raise unconfirmed()
            prior = connection.execute(
                "SELECT event_id,receipt_ref,observed_at FROM product_device_playback_receipts WHERE playback_id=? "
                "AND event_id=?",
                (str(identifier), str(body.event_id)),
            ).fetchone()
            if prior is not None:
                return self.playback.record_event(
                    connection, latest, session.identity.user_id, body, request_id, confirmed.observed_at
                )
            previous = connection.execute(
                "SELECT max(observed_at) FROM product_device_playback_receipts WHERE playback_id=?",
                (str(identifier),),
            ).fetchone()[0]
            if previous is not None and confirmed.observed_at.timestamp() < previous:
                raise unconfirmed()
            if body.type == "started":
                started = connection.execute(
                    "SELECT dispatched_at,valid_until FROM product_device_playback_commands "
                    "WHERE playback_id=? AND action='start' AND dispatched_at IS NOT NULL",
                    (str(identifier),),
                ).fetchone()
                if started is None or not started[0] <= confirmed.observed_at.timestamp() <= started[1]:
                    raise unconfirmed()
            updated = self.playback.record_event(
                connection, latest, session.identity.user_id, body, request_id, confirmed.observed_at
            )
            connection.execute(
                "INSERT INTO product_device_playback_receipts VALUES (?,?,?,?,?,?,?)",
                (
                    str(identifier),
                    str(body.event_id),
                    str(link.binding_id),
                    confirmed.protocol_version,
                    confirmed.event.receipt_ref,
                    confirmed.observed_at.timestamp(),
                    updated.revision,
                ),
            )
            item = store.command(connection, identifier, link.command_id)
            terminal = updated.status not in ACTIVE
            if (
                item is not None
                and item.dispatched_at is not None
                and body.type == EXPECTED_EVENT[item.action]
                and confirmed.observed_at.timestamp() >= item.dispatched_at
            ):
                store.set_command(connection, link, item, "confirmed")
                store.set_delivery(connection, link, "confirmed", active=not terminal)
            elif terminal:
                store.set_delivery(connection, link, "confirmed", active=False)
            return updated
