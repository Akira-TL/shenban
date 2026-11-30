import sqlite3
from datetime import UTC, datetime

from pydantic import TypeAdapter

from shenban.product.identity.models import MembershipView, Role

STATUS_SQL = "CASE WHEN m.expires_at <= ? THEN 'expired' WHEN o.status != 'active' THEN 'suspended' ELSE m.status END"


def membership_from_row(row: sqlite3.Row) -> MembershipView:
    lists = TypeAdapter(tuple[str, ...])
    return MembershipView(
        membership_id=row["membership_id"],
        user_id=row["user_id"],
        org_id=row["org_id"],
        role=Role(row["role"]),
        resources=lists.validate_json(row["resources_json"]),
        actions=lists.validate_json(row["actions_json"]),
        status=row["effective_status"],
        expires_at=datetime.fromtimestamp(row["expires_at"], UTC),
        revision=row["revision"],
    )


def memberships(
    connection: sqlite3.Connection, user_id: str, now: datetime, *, include_synthetic: bool
) -> tuple[MembershipView, ...]:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    rows = cursor.execute(
        "SELECT m.*, " + STATUS_SQL + " AS effective_status "
        "FROM product_memberships m JOIN product_organizations o ON o.org_id = m.org_id "
        "WHERE m.user_id = ? AND (? OR o.data_origin = 'real') ORDER BY m.created_at DESC, m.membership_id DESC",
        (now.timestamp(), user_id, include_synthetic),
    ).fetchall()
    return tuple(membership_from_row(row) for row in rows)
