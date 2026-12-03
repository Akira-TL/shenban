from typing import Literal
from uuid import UUID

from shenban.product.devices.media.playback import Action
from shenban.product.devices.models import Connection
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.expression_sessions.playback.models import PlaybackAttempt
from shenban.product.scenes.models import Revision

Delivery = Literal["reserved", "preparing", "awaiting_receipt", "confirmed", "unknown", "unavailable", "cancelled"]
CommandState = Literal["queued", "working", "sent", "confirmed", "unknown", "rejected", "cancelled"]


class DeviceCommand(FrozenModel):
    command_id: UUID
    action: Action
    expected_revision: Revision


class DevicePlaybackView(PlaybackAttempt):
    target: Literal["device"] = "device"
    device_id: UUID
    connection: Connection
    delivery: Delivery
    command_id: UUID | None = None
    command_action: Action | None = None
    command_state: CommandState | None = None


def not_configured() -> ProductError:
    return ProductError(503, "DEVICE_UNAVAILABLE", "当前没有可核验的外接播报服务。", retryable=True)
