from datetime import datetime

from shenban.product.database import Clock
from shenban.product.devices.adapter import BindRequest, BindResult, DeviceAdapter
from shenban.product.devices.models import Candidate
from shenban.product.errors import ProductError


def observe_erasure_pairing(
    adapter: DeviceAdapter,
    request: BindRequest,
    candidate: Candidate,
    physically_confirmed_at: datetime,
    clock: Clock,
) -> BindResult | None:
    if (request.device_id, request.protocol_version) != (candidate.device_id, candidate.protocol_version):
        return None
    requested_at = clock()
    if requested_at.utcoffset() is None:
        return None
    try:
        result = adapter.call("pairing/binding", request, BindResult, requested_at)
    except ProductError:
        return None
    expected = (request.binding_id, request.pairing_id, request.device_id)
    if (result.binding_id, result.pairing_id, result.device_id) != expected:
        return None
    receipt = result.receipt
    if result.status == "rejected":
        return result if receipt is None else None
    if result.status != "bound" or receipt is None:
        return None
    device = receipt.device
    now = clock()
    if (
        (receipt.binding_id, receipt.pairing_id, device.device_id) != expected
        or (device.model_id, device.protocol_version, device.identifier_suffix)
        != (candidate.model_id, candidate.protocol_version, candidate.identifier_suffix)
        or not (receipt.authenticated and receipt.physically_confirmed and receipt.capabilities_read)
        or physically_confirmed_at.utcoffset() is None
        or now.utcoffset() is None
        or not physically_confirmed_at <= receipt.telemetry.observed_at <= now
    ):
        return None
    return result
