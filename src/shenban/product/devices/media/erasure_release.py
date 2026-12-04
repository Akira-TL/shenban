from uuid import UUID

from shenban.product.database import Clock
from shenban.product.devices.adapter import ActionReceipt, ActionRequest, DeviceAdapter, DeviceTarget
from shenban.product.errors import ProductError


def request_release(
    adapter: DeviceAdapter, target: DeviceTarget, operation_id: UUID, clock: Clock, *, retry: bool
) -> ActionReceipt | None:
    request = ActionRequest(
        binding_id=target.binding_id,
        device_id=target.device_id,
        protocol_version=target.protocol_version,
        adapter_ref=target.adapter_ref,
        operation_id=operation_id,
        operation_kind="unbind",
    )
    operations = ("bindings/status", "bindings/release") if retry else ("bindings/release",)
    for operation in operations:
        try:
            receipt = adapter.call(operation, request, ActionReceipt, clock())
        except ProductError:
            continue
        if (receipt.operation_id, receipt.binding_id, receipt.device_id, receipt.protocol_version, receipt.kind) != (
            request.operation_id,
            request.binding_id,
            request.device_id,
            request.protocol_version,
            request.operation_kind,
        ):
            continue
        if receipt.status == "succeeded" and receipt.credentials_cleared:
            return receipt
        if receipt.status == "sent" or (receipt.status == "failed" and receipt.definitely_not_applied):
            return None
    return None
