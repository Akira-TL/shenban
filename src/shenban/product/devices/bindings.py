from dataclasses import replace
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt

from shenban.product.database import Clock
from shenban.product.devices.action_store import ensure_idle, in_progress, latest_action
from shenban.product.devices.adapter import DeviceAdapter, DeviceTarget, Observation, unavailable
from shenban.product.devices.authority import DeviceAuthority
from shenban.product.devices.models import BindingStatus, Connection, DeviceWorkspace, FirmwareChoice, Opaque
from shenban.product.devices.store import (
    BindingRecord,
    active_binding,
    binding_claimed,
    child_bindings,
    missing,
    save_binding,
    transaction,
)
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession


class DeviceBindings:
    def __init__(self, authority: DeviceAuthority) -> None:
        self.authority = authority
        self.access, self.adapter = authority.access, authority.adapter

    def workspace(self, session: ActiveSession, child_id: UUID) -> DeviceWorkspace:
        with transaction(self.access.settings) as conn:
            scope = self.authority.child(conn, session, child_id)
            policy = self.adapter.policy(self.access.clock())
            row = conn.execute(
                "SELECT nickname, data_origin FROM product_children WHERE child_id = ?", (str(child_id),)
            ).fetchone()
            if row is None:
                raise missing()
            if row[1] == "synthetic" and not self.adapter.config.allow_synthetic:
                policy = None
            devices = tuple(
                value for value in child_bindings(conn, child_id) if str(value.guardian_id) == scope.guardian_id
            )
            platforms = (
                tuple(sorted({platform for item in policy.protocols for platform in item.platforms})) if policy else ()
            )
            return DeviceWorkspace(
                child_id=child_id,
                nickname=row[0],
                configured=policy is not None,
                guardian_controls=scope.actor_id == scope.guardian_id,
                platforms=platforms,
                bindings=devices,
                network_discovery=policy is not None and self.adapter.network_discovery,
            )

    def by_device(self, session: ActiveSession, device_id: UUID) -> BindingRecord:
        with transaction(self.access.settings) as conn:
            record = active_binding(conn, device_id)
            if record is None:
                raise missing()
            return self.authority.for_binding(conn, session, record.view.binding_id)[0]

    def observe(self, session: ActiveSession, binding_id: UUID) -> tuple[BindingRecord, Connection]:
        with transaction(self.access.settings) as conn:
            record, scope = self.authority.for_binding(conn, session, binding_id)
            if record.view.status != "bound" or binding_claimed(conn, record.view.device_id):
                return record, "disconnected" if record.view.status == "unbound" else "unknown"
            try:
                self.authority.enable(conn, scope, self.access.clock())
                self.adapter.protocol(record.view, self.access.clock())
            except ProductError:
                return record, "unknown"
        try:
            reply = self.adapter.call("devices/telemetry", record.target(), Observation, self.access.clock())
            if (reply.binding_id, reply.device_id, reply.protocol_version) != (
                binding_id,
                record.view.device_id,
                record.view.protocol_version,
            ):
                raise unavailable()
        except ProductError:
            return record, "unknown"
        with transaction(self.access.settings, write=True) as conn:
            current, current_scope = self.authority.for_binding(conn, session, binding_id)
            if (
                current_scope != scope
                or current.view != record.view
                or current.adapter_ref != record.adapter_ref
                or binding_claimed(conn, record.view.device_id)
            ):
                return current, "unknown"
            last = current.telemetry
            if last is not None and (
                last.observed_at > reply.telemetry.observed_at or last.device_revision > reply.telemetry.device_revision
            ):
                return current, "unknown"
            try:
                live = self.adapter.live(reply.telemetry, self.access.clock())
            except ProductError:
                return current, "unknown"
            if live == "unknown":
                return current, "unknown"
            saved = replace(current, telemetry=reply.telemetry)
            save_binding(conn, saved, current)
            return saved, live

    def state(self, session: ActiveSession, binding_id: UUID) -> BindingStatus:
        observed, connection = self.observe(session, binding_id)
        with transaction(self.access.settings) as conn:
            current, _ = self.authority.for_binding(conn, session, binding_id)
            operation = in_progress(conn, binding_id)
            latest = latest_action(conn, binding_id)
            if current.view.status == "unbound":
                connection = "disconnected"
            elif (
                connection == "unknown"
                or current.view != observed.view
                or current.adapter_ref != observed.adapter_ref
                or current.telemetry is None
                or binding_claimed(conn, current.view.device_id)
            ):
                connection = "unknown"
            else:
                try:
                    connection = self.adapter.live(current.telemetry, self.access.clock())
                except ProductError:
                    connection = "unknown"
        choices = self._firmware_choices(current, connection) if operation is None else ()
        return BindingStatus(
            binding=current.view,
            telemetry=current.telemetry,
            connection=connection,
            firmware_choices=choices,
            active_operation=operation.view if operation is not None else None,
            latest_operation=latest.view if latest is not None else None,
        )

    def _firmware_choices(self, record: BindingRecord, connection: Connection) -> tuple[FirmwareChoice, ...]:
        telemetry = record.telemetry
        if connection != "connected" or telemetry is None or not record.view.capabilities.firmware:
            return ()
        try:
            policy = self.adapter.protocol(record.view, self.access.clock())
        except ProductError:
            return ()
        return tuple(
            FirmwareChoice(
                firmware_version_id=item.firmware_version_id,
                minimum_battery_percent=item.minimum_battery_percent,
                recovery_instructions=item.recovery_instructions,
            )
            for item in policy.firmware
            if telemetry.firmware_version_id in item.from_versions
        )

    def require_media(
        self,
        session: ActiveSession,
        child_id: UUID,
        device_id: UUID,
        capability: Literal["playback", "stop_recording"],
    ) -> DeviceTarget:
        record = self.by_device(session, device_id)
        if record.view.child_id != child_id:
            raise missing()
        observed, connection = self.observe(session, record.view.binding_id)
        with transaction(self.access.settings) as conn:
            current, _ = self.authority.for_binding(conn, session, observed.view.binding_id)
            ensure_idle(conn, current)
            if current.view != observed.view or connection != "connected" or current.telemetry is None:
                raise ProductError(409, "DEVICE_NOT_CONNECTED", "当前未确认设备连接，已阻止外接设备传输")
            capabilities = self.adapter.approved_capabilities(current.view, self.access.clock())
            allowed = capabilities.playback if capability == "playback" else capabilities.stop_recording
            if not allowed or self.adapter.live(current.telemetry, self.access.clock()) != "connected":
                raise ProductError(409, "DEVICE_CAPABILITY_UNAVAILABLE", "设备能力或现场连接状态无法核验")
            return current.target()


class MediaReceiptInput(ApiModel):
    resource_id: UUID
    event_id: UUID
    event_type: Literal["started", "paused", "resumed", "ended", "stopped", "failed", "recording_stopped"]
    position_ms: Annotated[StrictInt, Field(ge=0)] | None = None
    receipt_ref: Annotated[Opaque, Field(repr=False)]


class MediaReceiptQuery(DeviceTarget):
    event: MediaReceiptInput


class DeviceMediaConfirmation(MediaReceiptQuery):
    confirmed: StrictBool
    observed_at: AwareDatetime


def read_media_receipt(
    adapter: DeviceAdapter, target: DeviceTarget, event: MediaReceiptInput, clock: Clock
) -> DeviceMediaConfirmation:
    lookup = MediaReceiptQuery(**target.model_dump(), event=event)
    reply = adapter.call("media/verify", lookup, DeviceMediaConfirmation, clock())
    matches = MediaReceiptQuery.model_validate(reply.model_dump(exclude={"confirmed", "observed_at"}))
    if matches != lookup or not reply.confirmed or reply.observed_at > clock():
        raise ProductError(409, "DEVICE_RECEIPT_UNCONFIRMED", "设备动作尚未取得可核验的实际回执")
    return reply


def verify_media_receipt(
    bindings: DeviceBindings, session: ActiveSession, child_id: UUID, binding_id: UUID, event: MediaReceiptInput
) -> DeviceMediaConfirmation:
    with transaction(bindings.access.settings) as conn:
        record, _ = bindings.authority.for_binding(conn, session, binding_id)
        if record.view.child_id != child_id or record.view.status != "bound":
            raise missing()
        target = record.target()
    reply = read_media_receipt(bindings.adapter, target, event, bindings.access.clock)
    with transaction(bindings.access.settings) as conn:
        current, _ = bindings.authority.for_binding(conn, session, binding_id)
        if (
            current.view != record.view
            or current.adapter_ref != record.adapter_ref
            or binding_claimed(conn, record.view.device_id)
        ):
            raise missing()
    return reply
