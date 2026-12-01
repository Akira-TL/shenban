import sqlite3
from datetime import datetime
from uuid import uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.families.members.models import FamilyMember
from shenban.product.families.members.service import member_from_row
from shenban.product.families.relationships.models import FamilyRelationshipOperation, FamilyRelationshipRevokedEvent
from shenban.product.grants.models import DataOrigin


def member(connection: sqlite3.Connection, child_id: str, relationship_id: str, origin: DataOrigin) -> FamilyMember:
    row = connection.execute(
        "SELECT g.relationship_id, g.child_id, g.guardian_id, g.role, g.status AS relationship_status, "
        "g.verified_at, g.archived_at, g.revision, g.created_at, g.updated_at, g.created_by, "
        "u.display_name, u.status AS account_status FROM guardian_children g "
        "JOIN identity_users u ON u.user_id = g.guardian_id WHERE g.child_id = ? AND g.relationship_id = ?",
        (child_id, relationship_id),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前孩子可管理的监护关系")
    return member_from_row(row, origin)


def operation_from_row(row: sqlite3.Row, origin: DataOrigin) -> FamilyRelationshipOperation:
    try:
        result = FamilyRelationshipOperation.model_validate_json(row["result_json"])
        if (result.operation_id, result.child_id, result.result.relationship_id, result.result.data_origin) != (
            row["operation_id"],
            row["child_id"],
            row["relationship_id"],
            origin,
        ):
            raise ValueError("原操作绑定不一致")
        return result
    except (ValueError, TypeError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "关系原操作资料暂时无法核对，请联系维护人员") from None


def audit_event(
    connection: sqlite3.Connection, actor_id: str, view: FamilyMember, request_id: str, now: datetime
) -> None:
    action = "guardian_relationship.revoked"
    connection.execute(
        "INSERT INTO product_audit_events "
        "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
        "request_id, server_time, result) "
        "VALUES (?, ?, NULL, ?, 'guardian_relationship', ?, ?, ?, NULL, ?, ?, 'success')",
        (
            str(uuid4()),
            actor_id,
            view.child_id,
            view.relationship_id,
            action,
            AuditDiff(fields=("status", "reason"), revision=view.revision).model_dump_json(by_alias=True),
            request_id,
            now.timestamp(),
        ),
    )
    event = FamilyRelationshipRevokedEvent(
        relationship_id=view.relationship_id,
        child_id=view.child_id,
        guardian_id=view.guardian_id,
        revision=view.revision,
    )
    connection.execute(
        "INSERT INTO product_outbox "
        "(event_id, event_type, resource_id, child_id, resource_version, occurred_at, payload_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            str(uuid4()),
            action,
            view.relationship_id,
            view.child_id,
            view.revision,
            now.timestamp(),
            event.model_dump_json(by_alias=True),
        ),
    )
