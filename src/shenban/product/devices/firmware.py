import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.devices.action_store import (
    ActionDetails,
    ensure_idle,
    in_progress,
    previous_action,
    require_action,
    save_action,
)
from shenban.product.devices.actions import DeviceActions
from shenban.product.devices.adapter import FirmwareRequest, PreflightReceipt, RecoveryRequest, UpgradeRequest
from shenban.product.devices.authority import consume_proof, require_proof
from shenban.product.devices.media.recording_store import require_idle as require_capture_idle
from shenban.product.devices.media.store import require_idle as require_playback_idle
from shenban.product.devices.models import (
    FirmwareApproval,
    GuardianScope,
    OperationView,
    RecoverInput,
    Telemetry,
    UpgradeInput,
)
from shenban.product.devices.store import BindingRecord, audit_device, binding_claimed, busy, conflict, transaction
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest


def upgrade_unavailable() -> ProductError:
    return ProductError(409, "FIRMWARE_NOT_APPROVED", "该型号、版本、签名或恢复方案未满足升级条件")


def _require_media_idle(conn: sqlite3.Connection, device_id: UUID, now: datetime) -> None:
    require_capture_idle(conn, device_id, now)
    require_playback_idle(conn, device_id, now)


class DeviceFirmware:
    def __init__(self, actions: DeviceActions) -> None:
        self.actions = actions
        self.bindings, self.authority, self.adapter, self.access = (
            actions.bindings,
            actions.authority,
            actions.adapter,
            actions.access,
        )

    def _eligible(
        self,
        current: BindingRecord,
        version: str,
        now: datetime,
    ) -> tuple[Telemetry, FirmwareApproval, str]:
        telemetry = current.telemetry
        if telemetry is None or self.adapter.live(telemetry, now) != "connected":
            raise ProductError(409, "DEVICE_NOT_CONNECTED", "升级需要可核验的设备连接")
        capabilities = self.adapter.approved_capabilities(current.view, now)
        policy = self.adapter.protocol(current.view, now)
        release = next((row for row in policy.firmware if row.firmware_version_id == version), None)
        source = telemetry.firmware_version_id
        if not capabilities.firmware or release is None or source is None or source not in release.from_versions:
            raise upgrade_unavailable()
        if telemetry.battery_percent is None or telemetry.battery_percent < release.minimum_battery_percent:
            raise ProductError(409, "FIRMWARE_BATTERY_REQUIRED", "请先确认设备电量达到获准的升级条件")
        return telemetry, release, source

    def upgrade(
        self, session: ActiveSession, device_id: UUID, body: UpgradeInput, key: str, request_id: str
    ) -> OperationView:
        binding_id = self.bindings.by_device(session, device_id).view.binding_id
        key_digest = secret_digest(key)
        digest = secret_digest(body.model_dump_json(exclude={"guardian_proof_ref"}))
        with transaction(self.access.settings) as conn:
            record, scope = self.authority.for_binding(conn, session, binding_id, guardian=True)
            cached = previous_action(conn, binding_id, scope.actor_id, "upgrade", key_digest, digest)
            if cached is not None:
                return cached.view
            ensure_idle(conn, record)
            _require_media_idle(conn, record.view.device_id, self.access.clock())
            intent = GuardianScope(
                action="upgrade",
                expected_revision=record.view.revision,
                firmware_version_id=body.firmware_version_id,
            )
            require_proof(conn, session, record, scope, intent, body.guardian_proof_ref, self.access.clock())
        observed, connection = self.bindings.observe(session, binding_id)
        now = self.access.clock()
        if connection != "connected" or observed.view.revision != intent.expected_revision:
            raise ProductError(409, "DEVICE_STATE_CHANGED", "连接或绑定状态已变化，请重新核对")
        telemetry, release, source = self._eligible(observed, body.firmware_version_id, now)
        query = FirmwareRequest(
            **observed.target().model_dump(),
            model_id=observed.view.model_id,
            current_version_id=source,
            expected_device_revision=telemetry.device_revision,
            release=release,
        )
        evidence = self.adapter.call("firmware/preflight", query, PreflightReceipt, now)
        if (
            not evidence.signature_valid
            or not evidence.recovery_available
            or (
                evidence.binding_id,
                evidence.device_id,
                evidence.model_id,
                evidence.protocol_version,
                evidence.current_version_id,
                evidence.firmware_version_id,
                evidence.package_sha256,
                evidence.signing_key_id,
                evidence.recovery_plan_id,
            )
            != (
                binding_id,
                device_id,
                observed.view.model_id,
                observed.view.protocol_version,
                source,
                release.firmware_version_id,
                release.package_sha256,
                release.signing_key_id,
                release.recovery_plan_id,
            )
        ):
            raise upgrade_unavailable()
        with transaction(self.access.settings, write=True) as conn:
            current, scope = self.authority.for_binding(conn, session, binding_id, guardian=True)
            cached = previous_action(conn, binding_id, scope.actor_id, "upgrade", key_digest, digest)
            if cached is not None:
                return cached.view
            now = self.access.clock()
            self.authority.enable(conn, scope, now)
            ensure_idle(conn, current)
            _require_media_idle(conn, current.view.device_id, now)
            if current.view.revision != intent.expected_revision:
                raise conflict(current.view.revision)
            latest, policy_release, current_version = self._eligible(current, body.firmware_version_id, now)
            if evidence.valid_until <= now or (latest.device_revision, policy_release, current_version) != (
                telemetry.device_revision,
                release,
                source,
            ):
                raise ProductError(409, "DEVICE_STATE_CHANGED", "设备状态或验签凭据已变化，请重新核对")
            consume_proof(conn, session, current, scope, intent, body.guardian_proof_ref, now)
            view = OperationView(
                operation_id=uuid4(),
                kind="upgrade",
                status="queued",
                firmware_version_id=release.firmware_version_id,
                recovery_instructions=release.recovery_instructions,
            )
            details = ActionDetails(
                submitted_at=now,
                expected_device_revision=latest.device_revision,
                original_version_id=source,
                firmware=release,
            )
            job = save_action(conn, current, scope.actor_id, view, details, key_digest, digest)
            audit_device(
                conn,
                scope.actor_id,
                current.view.child_id,
                view.operation_id,
                "device.upgrade.accepted",
                current.view.revision,
                ("status", "firmwareVersionId"),
                request_id,
                now,
            )
        command = UpgradeRequest(
            **current.target().model_dump(),
            operation_id=view.operation_id,
            operation_kind="upgrade",
            expected_device_revision=latest.device_revision,
            firmware_version_id=release.firmware_version_id,
            package_sha256=release.package_sha256,
            preflight_ref=evidence.reference,
        )
        return self.actions.dispatch(session, current, job, "firmware/start", command, request_id)

    def recover(
        self,
        session: ActiveSession,
        device_id: UUID,
        job_id: UUID,
        body: RecoverInput,
        key: str,
        request_id: str,
    ) -> OperationView:
        binding_id = self.bindings.by_device(session, device_id).view.binding_id
        key_digest, digest = secret_digest(key), secret_digest(str(job_id))
        with transaction(self.access.settings, write=True) as conn:
            current, scope = self.authority.for_binding(conn, session, binding_id, guardian=True)
            cached = previous_action(conn, binding_id, scope.actor_id, "recover", key_digest, digest)
            if cached is not None:
                return cached.view
            original = require_action(conn, binding_id, job_id, "upgrade")
            active = in_progress(conn, binding_id)
            if (
                active != original
                or original.view.status != "recovery_required"
                or current.view.status != "bound"
                or binding_claimed(conn, current.view.device_id)
            ):
                raise busy()
            now = self.access.clock()
            self.authority.enable(conn, scope, now)
            approval = self.adapter.protocol(current.view, now)
            release = original.details.firmware
            previous_version = original.details.original_version_id
            if release is None or previous_version is None or release not in approval.firmware:
                raise upgrade_unavailable()
            intent = GuardianScope(action="recover", expected_revision=current.view.revision, upgrade_job_id=job_id)
            consume_proof(conn, session, current, scope, intent, body.guardian_proof_ref, now)
            view = OperationView(
                operation_id=uuid4(),
                kind="recover",
                status="queued",
                firmware_version_id=release.firmware_version_id,
                recovery_instructions=release.recovery_instructions,
            )
            details = ActionDetails(
                submitted_at=now, original_version_id=previous_version, firmware=release, upgrade_job_id=job_id
            )
            job = save_action(conn, current, scope.actor_id, view, details, key_digest, digest)
            audit_device(
                conn,
                scope.actor_id,
                current.view.child_id,
                view.operation_id,
                "device.recover.accepted",
                current.view.revision,
                ("status",),
                request_id,
                now,
            )
        request = RecoveryRequest(
            **current.target().model_dump(),
            operation_id=view.operation_id,
            operation_kind="recover",
            upgrade_job_id=job_id,
            original_version_id=previous_version,
            firmware_version_id=release.firmware_version_id,
            recovery_plan_id=release.recovery_plan_id,
        )
        return self.actions.dispatch(session, current, job, "firmware/recover", request, request_id)
