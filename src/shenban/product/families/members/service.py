import sqlite3
from datetime import UTC, datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.families.members.models import FamilyMember, FamilyMemberPage
from shenban.product.families.members.paging import FamilyMemberCursor, decode_cursor
from shenban.product.grants.models import DataOrigin
from shenban.product.grants.ownership import require_owner
from shenban.product.identity.models import ActiveSession


def member_from_row(row: sqlite3.Row, data_origin: DataOrigin) -> FamilyMember:
    try:
        return FamilyMember(
            relationship_id=row["relationship_id"],
            child_id=row["child_id"],
            guardian_id=row["guardian_id"],
            display_name=row["display_name"],
            account_status=row["account_status"],
            role=row["role"],
            relationship_status=row["relationship_status"],
            verified_at=datetime.fromtimestamp(row["verified_at"], UTC) if row["verified_at"] is not None else None,
            archived_at=datetime.fromtimestamp(row["archived_at"], UTC) if row["archived_at"] is not None else None,
            revision=row["revision"],
            created_at=datetime.fromtimestamp(row["created_at"], UTC),
            updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
            created_by=row["created_by"],
            data_origin=data_origin,
        )
    except (ValueError, TypeError, OverflowError, OSError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭关系记录暂时无法核对，请联系维护人员") from None


class FamilyMembers:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities

    def list(
        self,
        session: ActiveSession,
        child_id: str,
        *,
        include_history: bool = False,
        limit: int = 20,
        cursor: str | None = None,
    ) -> FamilyMemberPage:
        try:
            with connect(self.settings) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN")
                now = self.clock()
                owner = require_owner(connection, self.settings, self.identities, session, child_id, now)
                position = decode_cursor(cursor, owner.identity.user_id, child_id, include_history)
                created_at = position.created_at if position is not None else None
                relationship_id = str(position.relationship_id) if position is not None else None
                rows = connection.execute(
                    "SELECT g.relationship_id, g.child_id, g.guardian_id, g.role, g.status AS relationship_status, "
                    "g.verified_at, g.archived_at, g.revision, g.created_at, g.updated_at, g.created_by, "
                    "u.display_name, u.status AS account_status FROM guardian_children g "
                    "JOIN identity_users u ON u.user_id = g.guardian_id WHERE g.child_id = ? "
                    "AND (? OR (g.status = 'verified' AND g.archived_at IS NULL "
                    "AND g.verified_at IS NOT NULL AND g.verified_at <= ?)) "
                    "AND (? IS NULL OR g.created_at < ? OR (g.created_at = ? AND g.relationship_id < ?)) "
                    "ORDER BY g.created_at DESC, g.relationship_id DESC LIMIT ?",
                    (
                        child_id,
                        include_history,
                        now.timestamp(),
                        created_at,
                        created_at,
                        created_at,
                        relationship_id,
                        limit + 1,
                    ),
                ).fetchall()
                members = tuple(member_from_row(row, owner.data_origin) for row in rows[:limit])
                next_cursor = None
                if len(rows) > limit and members:
                    last = rows[limit - 1]
                    next_cursor = FamilyMemberCursor(
                        actor_id=UUID(owner.identity.user_id),
                        child_id=UUID(child_id),
                        include_history=include_history,
                        created_at=last["created_at"],
                        relationship_id=UUID(last["relationship_id"]),
                    ).encode()
                return FamilyMemberPage(members=members, next_cursor=next_cursor)
        except sqlite3.Error:
            raise ProductError(
                503, "SERVICE_UNAVAILABLE", "家庭成员列表当前不可读取，请稍后重试", retryable=True
            ) from None
