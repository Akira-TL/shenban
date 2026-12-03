from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, model_validator

from shenban.product.errors import ApiModel
from shenban.product.responses import ApiMeta, ApiReply

DeliveryState = Literal["pending", "delivered", "acknowledged", "failed"]


class DeliveryReceipt(ApiModel):
    delivery_id: UUID
    event_id: UUID
    child_id: UUID
    plan_version_id: UUID
    version: int = Field(ge=1)
    state: DeliveryState
    attempts: int = Field(ge=0)
    delivered_at: AwareDatetime | None
    acknowledged_at: AwareDatetime | None


class Notification(ApiModel):
    notification_id: UUID
    recipient_id: UUID
    event_id: UUID
    event_type: str
    child_id: UUID
    resource_id: UUID
    resource_version: int = Field(ge=1)
    read_at: AwareDatetime | None
    created_at: AwareDatetime


class NotificationMeta(ApiMeta):
    as_of: AwareDatetime
    checkpoint: str | None = None


class InboxCheckpoint(ApiModel):
    session_id: UUID
    checkpoint: str = Field(pattern=r"^[a-f0-9]{64}$")


class NotificationPage(ApiReply[tuple[Notification, ...]]):
    meta: NotificationMeta


class MarkRead(ApiModel):
    ids: Annotated[tuple[UUID, ...], Field(min_length=1, max_length=100)] | None = None
    all_before: AwareDatetime | None = None
    read: StrictBool

    @model_validator(mode="after")
    def validate_selection(self) -> Self:
        if not self.read or (self.ids is None) == (self.all_before is None):
            raise ValueError("请选择一组消息或一个查询快照，并确认标记已读")
        return self


class MarkReadResult(ApiModel):
    updated_count: int
