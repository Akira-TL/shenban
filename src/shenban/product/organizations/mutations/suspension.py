import sqlite3
from datetime import datetime
from uuid import UUID, uuid5

from shenban.product.errors import ApiModel
from shenban.product.organizations.mutations.models import MemberMutationOperation

MEMBER_SUSPENDED = "member.suspended"


class MemberSuspendedEvent(ApiModel):
    org_id: UUID
    operation_id: UUID


def suspension_event_id(membership_id: str, revision: int) -> UUID:
    return uuid5(UUID(membership_id), f"{MEMBER_SUSPENDED}:{revision}")


def record_suspension(connection: sqlite3.Connection, result: MemberMutationOperation, now: datetime) -> None:
    member = result.result
    if not connection.in_transaction or member.status != "suspended" or member.org_id != result.org_id:
        raise ValueError("停用事件必须引用同一事务提交的成员变更")
    payload = MemberSuspendedEvent(org_id=UUID(result.org_id), operation_id=UUID(result.operation_id))
    identifier = suspension_event_id(member.membership_id, member.revision)
    connection.execute(
        "INSERT INTO product_outbox "
        "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
        "VALUES (?,?,?,NULL,?,?,?)",
        (
            str(identifier),
            MEMBER_SUSPENDED,
            member.membership_id,
            member.revision,
            now.timestamp(),
            payload.model_dump_json(by_alias=True),
        ),
    )
