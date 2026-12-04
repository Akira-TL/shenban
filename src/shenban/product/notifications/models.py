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


class NotificationKey(ApiModel):
    notification_id: UUID
    event_id: UUID


class AcknowledgeNotifications(ApiModel):
    entries: Annotated[tuple[NotificationKey, ...], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def unique_notices(self) -> Self:
        if len({entry.notification_id for entry in self.entries}) != len(self.entries):
            raise ValueError("一次只能确认同一消息一次")
        return self


class ClientReceipt(ApiModel):
    notification_id: UUID
    event_id: UUID
    delivered_at: AwareDatetime
    received_at: AwareDatetime
    read_at: AwareDatetime | None


class StaffNoticeFields(ApiModel):
    notification_id: UUID
    recipient_id: UUID
    event_id: UUID
    org_id: UUID
    resource_id: UUID
    resource_version: int = Field(ge=1)
    created_at: AwareDatetime
    delivered_at: AwareDatetime
    received_at: AwareDatetime | None
    read_at: AwareDatetime | None


class CollaborationNotice(StaffNoticeFields):
    event_type: Literal["collaboration.assigned"]


class PlanDerivedNotice(StaffNoticeFields):
    event_type: Literal["plan.derived"]
    child_id: UUID


StaffNotice = Annotated[CollaborationNotice | PlanDerivedNotice, Field(discriminator="event_type")]


class CollaborationNotificationPage(ApiReply[tuple[StaffNotice, ...]]):
    meta: NotificationMeta


class DeadLetter(ApiModel):
    event_id: UUID
    event_type: str
    resource_id: UUID
    resource_version: int = Field(ge=1)
    reason_code: str
    attempts: int = Field(ge=1)
    dead_at: AwareDatetime
    last_failed_at: AwareDatetime
    revision: int = Field(ge=1)


class ReplayDelivery(ApiModel):
    expected_revision: Annotated[int, Field(strict=True, ge=1)]


class ReplayReceipt(ApiModel):
    event_id: UUID
    state: Literal["queued"] = "queued"
    queued_at: AwareDatetime
    revision: int = Field(ge=1)


class ReplayStatus(ApiModel):
    event_id: UUID
    operation_id: UUID
    queued_at: AwareDatetime
    revision: int = Field(ge=1)
    delivery_revision: int = Field(ge=1)
    delivery_state: Literal["queued", "retrying", "dead", "delivered"]
    delivered_at: AwareDatetime | None = None
    later_replayed: StrictBool
