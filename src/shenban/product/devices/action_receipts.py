from datetime import datetime

from shenban.product.devices.action_store import ActionRecord
from shenban.product.devices.adapter import ActionReceipt
from shenban.product.devices.models import DeviceCapabilities, OperationView, Setting


def setting_allowed(capabilities: DeviceCapabilities, kind: Setting, value: int | bool) -> bool:
    if kind == "set_volume":
        limits = capabilities.volume
        return type(value) is int and limits is not None and limits.minimum <= value <= limits.maximum
    return type(value) is bool and (capabilities.noise if kind == "noise" else capabilities.latency)


def unknown(before: ActionRecord) -> OperationView:
    return before.view.model_copy(update={"status": "unknown", "progress": None})


def accepted_receipt(
    before: ActionRecord, receipt: ActionReceipt, capabilities: DeviceCapabilities, now: datetime
) -> OperationView:
    status, kind = receipt.status, before.view.kind
    if status == "unknown":
        return unknown(before)
    if status == "failed":
        return (
            before.view.model_copy(update={"status": "failed", "progress": None})
            if receipt.definitely_not_applied
            else unknown(before)
        )
    if kind == "command":
        return command_result(before, receipt, capabilities, now)
    if kind == "unbind":
        if status == "sent" or (status == "succeeded" and receipt.credentials_cleared):
            return before.view.model_copy(update={"status": status})
        return unknown(before)
    if kind == "upgrade":
        return upgrade_result(before, receipt)
    return recovery_result(before, receipt)


def command_result(
    before: ActionRecord, receipt: ActionReceipt, capabilities: DeviceCapabilities, now: datetime
) -> OperationView:
    if receipt.status == "sent":
        return before.view.model_copy(update={"status": "sent"})
    command_type = before.view.command_type
    revision = before.details.expected_device_revision
    if (
        receipt.status not in ("acknowledged", "read_back")
        or command_type is None
        or receipt.command_type != command_type
        or receipt.actual_value is None
        or not setting_allowed(capabilities, command_type, receipt.actual_value)
        or revision is None
        or receipt.device_revision is None
        or receipt.device_revision < revision
    ):
        return unknown(before)
    if receipt.status == "acknowledged" and (
        receipt.ack_at is None
        or not before.details.submitted_at <= receipt.ack_at <= now
        or receipt.device_revision <= revision
    ):
        return unknown(before)
    return before.view.model_copy(
        update={
            "status": receipt.status,
            "actual_value": receipt.actual_value,
            "device_revision": receipt.device_revision,
            "ack_at": receipt.ack_at if receipt.status == "acknowledged" else None,
        }
    )


def upgrade_result(before: ActionRecord, receipt: ActionReceipt) -> OperationView:
    release = before.details.firmware
    if release is None or (receipt.firmware_version_id, receipt.package_sha256) != (
        release.firmware_version_id,
        release.package_sha256,
    ):
        return unknown(before)
    if receipt.status == "updating" and before.view.status == "verifying":
        return before.view
    if receipt.status in ("updating", "verifying"):
        if (
            before.view.progress is not None
            and receipt.progress is not None
            and receipt.progress < before.view.progress
        ):
            return before.view
        return before.view.model_copy(update={"status": receipt.status, "progress": receipt.progress})
    if receipt.status == "recovery_required":
        return before.view.model_copy(update={"status": "recovery_required", "progress": None})
    if (
        receipt.status == "succeeded"
        and receipt.image_verified
        and receipt.installed_version_id == release.firmware_version_id
    ):
        return before.view.model_copy(update={"status": "succeeded", "progress": receipt.progress})
    return unknown(before)


def recovery_result(before: ActionRecord, receipt: ActionReceipt) -> OperationView:
    release = before.details.firmware
    if release is None or receipt.firmware_version_id != release.firmware_version_id:
        return unknown(before)
    if receipt.status == "recovering":
        return before.view.model_copy(update={"status": "recovering", "progress": receipt.progress})
    installed = receipt.installed_version_id
    if (
        receipt.status != "recovered"
        or not receipt.image_verified
        or installed is None
        or installed not in (before.details.original_version_id, release.firmware_version_id)
        or (installed == release.firmware_version_id and receipt.package_sha256 != release.package_sha256)
    ):
        return unknown(before)
    return before.view.model_copy(
        update={
            "status": "recovered",
            "firmware_version_id": installed,
            "progress": receipt.progress,
        }
    )
