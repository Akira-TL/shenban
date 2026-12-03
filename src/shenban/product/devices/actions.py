from dataclasses import replace
from uuid import UUID, uuid4

from shenban.product.devices.action_receipts import accepted_receipt, setting_allowed, unknown
from shenban.product.devices.action_store import (
    FINISHED,
    ActionDetails,
    ActionKind,
    ActionRecord,
    ensure_idle,
    previous_action,
    require_action,
    save_action,
    update_action,
)
from shenban.product.devices.adapter import ActionReceipt, ActionRequest, CommandRequest, unavailable
from shenban.product.devices.authority import consume_proof
from shenban.product.devices.bindings import DeviceBindings
from shenban.product.devices.media.recording_store import require_idle as require_capture_idle
from shenban.product.devices.models import CommandInput, GuardianScope, OperationView, UnbindInput
from shenban.product.devices.store import BindingRecord, audit_device, conflict, missing, save_binding, transaction
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest

_STATUS_PATH = {
    "command": "commands/status",
    "unbind": "bindings/status",
    "upgrade": "firmware/status",
    "recover": "firmware/recoverystatus",
}


class DeviceActions:
    def __init__(self, bindings: DeviceBindings) -> None:
        self.bindings = bindings
        self.authority, self.access, self.adapter = bindings.authority, bindings.access, bindings.adapter

    def command(
        self, session: ActiveSession, device_id: UUID, body: CommandInput, key: str, request_id: str
    ) -> OperationView:
        record = self.bindings.by_device(session, device_id)
        key_digest, digest = secret_digest(key), secret_digest(body.model_dump_json())
        binding_id = record.view.binding_id
        with transaction(self.access.settings) as conn:
            _, scope = self.authority.for_binding(conn, session, binding_id)
            cached = previous_action(conn, binding_id, scope.actor_id, "command", key_digest, digest, body.command_id)
            if cached is not None:
                return cached.view
        observed, connection = self.bindings.observe(session, binding_id)
        with transaction(self.access.settings, write=True) as conn:
            current, scope = self.authority.for_binding(conn, session, binding_id)
            cached = previous_action(conn, binding_id, scope.actor_id, "command", key_digest, digest, body.command_id)
            if cached is not None:
                return cached.view
            now = self.access.clock()
            self.authority.enable(conn, scope, now)
            ensure_idle(conn, current)
            telemetry = current.telemetry
            if (
                connection != "connected"
                or current.view != observed.view
                or telemetry is None
                or self.adapter.live(telemetry, now) != "connected"
            ):
                raise ProductError(409, "DEVICE_NOT_CONNECTED", "设备没有可确认的连接，参数指令尚未送出")
            if telemetry.device_revision != body.expected_device_revision:
                raise conflict(telemetry.device_revision)
            capabilities = self.adapter.approved_capabilities(current.view, now)
            if not setting_allowed(capabilities, body.type, body.desired_value):
                raise ProductError(422, "DEVICE_PARAMETER_UNSUPPORTED", "该设备不支持此参数或目标值超出获准范围")
            view = OperationView(operation_id=body.command_id, kind="command", status="queued", command_type=body.type)
            details = ActionDetails(
                submitted_at=now,
                expected_device_revision=body.expected_device_revision,
                desired_value=body.desired_value,
            )
            action = save_action(conn, current, scope.actor_id, view, details, key_digest, digest)
            audit_device(
                conn,
                scope.actor_id,
                current.view.child_id,
                view.operation_id,
                "device.command.accepted",
                current.view.revision,
                ("status",),
                request_id,
                now,
            )
        target = CommandRequest(
            **current.target().model_dump(),
            operation_id=body.command_id,
            operation_kind="command",
            command_type=body.type,
            desired_value=body.desired_value,
            expected_device_revision=body.expected_device_revision,
        )
        return self.dispatch(session, current, action, "commands/start", target, request_id)

    def unbind(
        self, session: ActiveSession, binding_id: UUID, body: UnbindInput, key: str, request_id: str
    ) -> OperationView:
        key_digest = secret_digest(key)
        digest = secret_digest(body.model_dump_json(exclude={"guardian_proof_ref"}))
        with transaction(self.access.settings, write=True) as conn:
            current, scope = self.authority.for_binding(conn, session, binding_id, guardian=True)
            cached = previous_action(conn, binding_id, scope.actor_id, "unbind", key_digest, digest)
            if cached is not None:
                return cached.view
            now = self.access.clock()
            self.authority.enable(conn, scope, now)
            ensure_idle(conn, current)
            if current.view.revision != body.expected_revision:
                raise conflict(current.view.revision)
            require_capture_idle(conn, current.view.device_id, now)
            intent = GuardianScope(action="unbind", expected_revision=body.expected_revision)
            consume_proof(conn, session, current, scope, intent, body.guardian_proof_ref, now)
            locked = current.view.model_copy(update={"status": "unbinding", "revision": current.view.revision + 1})
            current_locked = replace(current, view=locked)
            save_binding(conn, current_locked, current)
            view = OperationView(operation_id=uuid4(), kind="unbind", status="queued")
            action = save_action(
                conn, current_locked, scope.actor_id, view, ActionDetails(submitted_at=now), key_digest, digest
            )
            audit_device(
                conn,
                scope.actor_id,
                current.view.child_id,
                view.operation_id,
                "device.unbind.accepted",
                locked.revision,
                ("status",),
                request_id,
                now,
            )
        request = ActionRequest(
            **current_locked.target().model_dump(), operation_id=view.operation_id, operation_kind="unbind"
        )
        return self.dispatch(session, current_locked, action, "bindings/release", request, request_id)

    def status(
        self, session: ActiveSession, binding_id: UUID, operation_id: UUID, kind: ActionKind, request_id: str
    ) -> OperationView:
        with transaction(self.access.settings) as conn:
            current, scope = self.authority.for_binding(conn, session, binding_id)
            record = require_action(conn, binding_id, operation_id, kind)
            if (
                kind == "command"
                and record.actor_id not in (scope.actor_id, scope.guardian_id)
                and scope.actor_id != scope.guardian_id
            ):
                raise missing()
            if record.view.status in FINISHED or record.view.status == "recovery_required":
                return record.view
            self.authority.enable(conn, scope, self.access.clock())
        request = ActionRequest(**current.target().model_dump(), operation_id=operation_id, operation_kind=kind)
        return self.dispatch(session, current, record, _STATUS_PATH[kind], request, request_id)

    def dispatch(
        self,
        session: ActiveSession,
        current: BindingRecord,
        reserved: ActionRecord,
        operation: str,
        request: ActionRequest,
        request_id: str,
    ) -> OperationView:
        try:
            receipt = self.adapter.call(operation, request, ActionReceipt, self.access.clock())
            if (
                receipt.operation_id,
                receipt.kind,
                receipt.binding_id,
                receipt.device_id,
                receipt.protocol_version,
            ) != (
                reserved.view.operation_id,
                reserved.view.kind,
                current.view.binding_id,
                current.view.device_id,
                current.view.protocol_version,
            ):
                raise unavailable()
            now = self.access.clock()
            capabilities = current.view.capabilities
            if reserved.view.kind == "command":
                capabilities = self.adapter.approved_capabilities(current.view, now)
            response = accepted_receipt(reserved, receipt, capabilities, now)
        except ProductError:
            response = unknown(reserved)
        return self._save_receipt(session, current, reserved, response, request_id)

    def _save_receipt(
        self, session: ActiveSession, record: BindingRecord, before: ActionRecord, view: OperationView, request_id: str
    ) -> OperationView:
        with transaction(self.access.settings, write=True) as conn:
            binding_id = record.view.binding_id
            current, _ = self.authority.for_binding(conn, session, binding_id)
            pending = require_action(conn, binding_id, before.view.operation_id, before.view.kind)
            if (
                pending.revision != before.revision
                or current.view.revision != record.view.revision
                or pending.view == view
            ):
                return pending.view
            result = update_action(conn, pending, view)
            if view.kind == "unbind" and view.status in ("succeeded", "failed"):
                detached = view.status == "succeeded"
                final = current.view.model_copy(
                    update={
                        "status": "unbound" if detached else "bound",
                        "revision": current.view.revision + 1,
                    }
                )
                saved = BindingRecord(
                    final, None if detached else current.telemetry, None if detached else current.adapter_ref
                )
                save_binding(conn, saved, current)
            if view.kind == "recover" and view.status == "recovered" and pending.details.upgrade_job_id is not None:
                upgrade = require_action(conn, binding_id, pending.details.upgrade_job_id, "upgrade")
                if upgrade.view.status == "recovery_required":
                    update_action(
                        conn,
                        upgrade,
                        upgrade.view.model_copy(
                            update={
                                "status": "recovered",
                                "firmware_version_id": view.firmware_version_id,
                            }
                        ),
                    )
            if view.status != pending.view.status:
                audit_device(
                    conn,
                    pending.actor_id,
                    current.view.child_id,
                    view.operation_id,
                    f"device.{view.kind}.{view.status}",
                    current.view.revision,
                    ("status",),
                    request_id,
                    self.access.clock(),
                )
            return result.view
