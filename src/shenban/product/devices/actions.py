import sqlite3
from dataclasses import replace
from datetime import timedelta
from threading import Event
from uuid import UUID, uuid4

from shenban.product.deletion_requests.whole_child import is_closed
from shenban.product.devices.action_receipts import accepted_receipt, setting_allowed, unknown
from shenban.product.devices.action_store import (
    FINISHED,
    ActionDetails,
    ActionKind,
    ActionRecord,
    action as stored_action,
    ensure_idle,
    previous_action,
    require_action,
    save_action,
    update_action,
)
from shenban.product.devices.adapter import ActionReceipt, ActionRequest, CommandRequest, unavailable
from shenban.product.devices.authority import consume_proof
from shenban.product.devices.bindings import DeviceBindings
from shenban.product.devices.media.erasure import CAPTURES, PLAYBACKS, has_table
from shenban.product.devices.models import CommandInput, GuardianScope, OperationView, UnbindInput
from shenban.product.devices.store import (
    BindingRecord,
    audit_device,
    binding,
    binding_claimed,
    conflict,
    missing,
    save_binding,
    transaction,
)
from shenban.product.errors import ProductError
from shenban.product.grants.ownership import owner_scope
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest

_STATUS_PATH = {
    "command": "commands/status",
    "unbind": "bindings/status",
    "upgrade": "firmware/status",
    "recover": "firmware/recoverystatus",
}
UNBIND_BATCH = 8
UNBIND_LEASE = timedelta(seconds=30)


def cancel_unstarted_media(conn: sqlite3.Connection, binding_id: UUID) -> None:
    if has_table(conn, CAPTURES):
        conn.execute(
            "UPDATE product_device_captures SET discarded=1,state='cancelled',connection='unknown',"
            "revision=revision+1 WHERE binding_id=? AND state='reserved' AND start_at IS NULL",
            (str(binding_id),),
        )
    if has_table(conn, PLAYBACKS):
        conn.execute(
            "UPDATE product_device_playbacks SET active=0,delivery='cancelled' "
            "WHERE binding_id=? AND active=1 AND start_dispatched=0",
            (str(binding_id),),
        )


def has_pending_media(conn: sqlite3.Connection, record: BindingRecord) -> bool:
    target = (str(record.view.binding_id), str(record.view.device_id))
    if (
        has_table(conn, CAPTURES)
        and conn.execute(
            "SELECT 1 FROM product_device_captures WHERE binding_id=? AND device_id=? "
            "AND start_at IS NOT NULL AND state NOT IN ('stopped','rejected','cancelled') LIMIT 1",
            target,
        ).fetchone()
        is not None
    ):
        return True
    return (
        has_table(conn, PLAYBACKS)
        and conn.execute(
            "SELECT 1 FROM product_device_playbacks WHERE binding_id=? AND device_id=? "
            "AND active=1 AND start_dispatched=1 LIMIT 1",
            target,
        ).fetchone()
        is not None
    )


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
            intent = GuardianScope(action="unbind", expected_revision=body.expected_revision)
            consume_proof(conn, session, current, scope, intent, body.guardian_proof_ref, now)
            view = OperationView(operation_id=uuid4(), kind="unbind", status="queued")
            save_action(
                conn,
                current,
                scope.actor_id,
                view,
                ActionDetails(submitted_at=now, unbind_binding_revision=current.view.revision),
                key_digest,
                digest,
            )
            cancel_unstarted_media(conn, binding_id)
            audit_device(
                conn,
                scope.actor_id,
                current.view.child_id,
                view.operation_id,
                "device.unbind.accepted",
                current.view.revision,
                ("status",),
                request_id,
                now,
            )
        try:
            return self.advance_unbind(view.operation_id, request_id) or view
        except ProductError:
            return view

    def advance_unbind(self, operation_id: UUID, request_id: str | None = None) -> OperationView | None:
        with transaction(self.access.settings, write=True) as conn:
            pending = stored_action(conn, operation_id)
            if pending is None or pending.view.kind != "unbind":
                return None
            original_revision = pending.details.unbind_binding_revision
            if original_revision is None or pending.view.status in FINISHED:
                return pending.view
            record = binding(conn, pending.binding_id)
            child = str(record.view.child_id)
            if (
                str(record.view.guardian_id) != pending.actor_id
                or is_closed(conn, child)
                or binding_claimed(conn, record.view.device_id)
            ):
                return pending.view
            now = self.access.clock()
            if pending.details.unbind_lease_until is not None and now < pending.details.unbind_lease_until:
                return pending.view
            try:
                identity = self.access.identities.identity(conn, pending.actor_id, now=now)
                owner = owner_scope(conn, self.access.settings, identity, child, now)
                self.adapter.require_policy(now)
            except ProductError:
                return pending.view
            if identity.status != "active" or (
                owner.data_origin == "synthetic" and not self.adapter.config.allow_synthetic
            ):
                return pending.view
            if has_pending_media(conn, record):
                return pending.view
            if (
                record.view.status == "bound"
                and pending.view.status == "queued"
                and record.view.revision == original_revision
            ):
                locked = record.view.model_copy(update={"status": "unbinding", "revision": original_revision + 1})
                reserved = replace(record, view=locked)
                save_binding(conn, reserved, record)
                record = reserved
                retry = False
            elif record.view.status == "unbinding" and record.view.revision == original_revision + 1:
                retry = True
            else:
                return pending.view
            details = pending.details.model_copy(update={"unbind_lease_until": now + UNBIND_LEASE})
            conn.execute(
                "UPDATE product_device_operations SET details_json=?,revision=revision+1 WHERE operation_id=?",
                (details.model_dump_json(by_alias=True), str(operation_id)),
            )
            pending = replace(pending, details=details, revision=pending.revision + 1)
            request = ActionRequest(**record.target().model_dump(), operation_id=operation_id, operation_kind="unbind")
        response = self.observe_action(record, pending, "bindings/status", request) if retry else unknown(pending)
        if response.status == "unknown":
            response = self.observe_action(record, pending, "bindings/release", request)
        with transaction(self.access.settings, write=True) as conn:
            latest = require_action(conn, pending.binding_id, operation_id, "unbind")
            current = binding(conn, pending.binding_id)
            if (
                is_closed(conn, str(current.view.child_id))
                or latest.revision != pending.revision
                or current.view != record.view
                or current.adapter_ref != record.adapter_ref
            ):
                return latest.view
            details = latest.details.model_copy(update={"unbind_lease_until": None})
            conn.execute(
                "UPDATE product_device_operations SET details_json=? WHERE operation_id=?",
                (details.model_dump_json(by_alias=True), str(operation_id)),
            )
            latest = replace(latest, details=details)
            return self.record_receipt(conn, current, latest, response, request_id or str(operation_id))

    def maintain_unbinds(self, stop: Event) -> None:
        after = ""
        while not stop.is_set():
            try:
                with transaction(self.access.settings) as conn:
                    rows = conn.execute(
                        "SELECT operation_id FROM product_device_operations WHERE kind='unbind' "
                        "AND status IN ('queued','sent','unknown') AND operation_id>? "
                        "AND json_extract(details_json,'$.unbindBindingRevision') IS NOT NULL "
                        "ORDER BY operation_id LIMIT ?",
                        (after, UNBIND_BATCH),
                    ).fetchall()
                after = rows[-1][0] if len(rows) == UNBIND_BATCH else ""
                for (identifier,) in rows:
                    if stop.is_set():
                        return
                    try:
                        self.advance_unbind(UUID(identifier))
                    except (ProductError, ValueError):
                        continue
            except (ProductError, ValueError):
                after = ""
            stop.wait(2)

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
            if (
                record.view.status in FINISHED
                or record.view.status == "recovery_required"
                or (kind == "unbind" and record.details.unbind_binding_revision is not None)
            ):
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
        response = self.observe_action(current, reserved, operation, request)
        return self._save_receipt(session, current, reserved, response, request_id)

    def observe_action(
        self, current: BindingRecord, reserved: ActionRecord, operation: str, request: ActionRequest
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
            return accepted_receipt(reserved, receipt, capabilities, now)
        except ProductError:
            return unknown(reserved)

    def _save_receipt(
        self, session: ActiveSession, record: BindingRecord, before: ActionRecord, view: OperationView, request_id: str
    ) -> OperationView:
        with transaction(self.access.settings, write=True) as conn:
            binding_id = record.view.binding_id
            current, _ = self.authority.for_binding(conn, session, binding_id)
            pending = require_action(conn, binding_id, before.view.operation_id, before.view.kind)
            if pending.revision != before.revision or current.view.revision != record.view.revision:
                return pending.view
            return self.record_receipt(conn, current, pending, view, request_id)

    def record_receipt(
        self,
        conn: sqlite3.Connection,
        current: BindingRecord,
        pending: ActionRecord,
        view: OperationView,
        request_id: str,
    ) -> OperationView:
        if pending.view == view:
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
            if detached:
                conn.execute("PRAGMA secure_delete=ON")
            saved = BindingRecord(
                final, None if detached else current.telemetry, None if detached else current.adapter_ref
            )
            save_binding(conn, saved, current)
        if view.kind == "recover" and view.status == "recovered" and pending.details.upgrade_job_id is not None:
            upgrade = require_action(conn, current.view.binding_id, pending.details.upgrade_job_id, "upgrade")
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
