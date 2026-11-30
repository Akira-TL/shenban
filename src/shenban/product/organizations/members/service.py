import sqlite3
from datetime import UTC, datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.organizations.access import OrganizationAccess
from shenban.product.organizations.members.models import MemberFilters, MemberView
from shenban.product.organizations.members.paging import MemberCursor, MemberPage, decode_cursor
from shenban.product.organizations.roster import STATUS_SQL, membership_from_row

ROLE_LABELS: dict[Role, str] = {
    Role.THERAPIST: "康复师",
    Role.COLLABORATOR: "协同人员",
    Role.TEACHER: "教师",
    Role.ALGORITHM: "算法研发",
    Role.ANNOTATOR: "数据标注",
    Role.SUPPORT: "运营支持",
    Role.REVIEWER: "审核员",
    Role.RELEASE_EXECUTOR: "发布执行人",
    Role.ADMIN: "管理员",
}


class MemberService:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock = access.settings, access.clock
        self.authority = OrganizationAccess(access.identities)

    def list(
        self,
        session: ActiveSession,
        org_id: str | None,
        filters: MemberFilters,
        *,
        limit: int = 20,
        cursor: str | None = None,
    ) -> MemberPage:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            connection.row_factory = sqlite3.Row
            now = self.clock()
            scope = self.authority.require(connection, session, now, "members.read", org_id)
            position = decode_cursor(cursor, session.identity.user_id, scope.org_id, filters)
            timestamp = position.created_at.timestamp() if position else None
            membership_id = str(position.membership_id) if position else None
            matching_roles = tuple(role.value for role, label in ROLE_LABELS.items() if filters.q in label)
            placeholders = ",".join("?" for _ in matching_roles) or "NULL"
            rows = connection.execute(
                "WITH members AS (SELECT m.*, u.display_name, " + STATUS_SQL + " AS effective_status "
                "FROM product_memberships m JOIN product_organizations o ON o.org_id = m.org_id "
                "JOIN identity_users u ON u.user_id = m.user_id WHERE m.org_id = ?) "
                "SELECT * FROM members WHERE (? IS NULL OR role = ?) AND (? IS NULL OR effective_status = ?) "
                "AND (instr(display_name, ?) > 0 OR instr(role, lower(?)) > 0 "
                f"OR role IN ({placeholders})) "
                "AND (? IS NULL OR created_at < ? OR (created_at = ? AND membership_id < ?)) "
                "ORDER BY created_at DESC, membership_id DESC LIMIT ?",
                (
                    now.timestamp(),
                    scope.org_id,
                    filters.role,
                    filters.role,
                    filters.status,
                    filters.status,
                    filters.q,
                    filters.q,
                    *matching_roles,
                    timestamp,
                    timestamp,
                    timestamp,
                    membership_id,
                    limit + 1,
                ),
            ).fetchall()
        members = tuple(
            MemberView(
                **membership_from_row(row).model_dump(),
                display_name=row["display_name"],
                created_at=datetime.fromtimestamp(row["created_at"], UTC),
                updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
                created_by=row["created_by"],
            )
            for row in rows[:limit]
        )
        next_cursor = None
        if len(rows) > limit and members:
            last = members[-1]
            next_cursor = MemberCursor(
                actor_id=UUID(session.identity.user_id),
                org_id=UUID(scope.org_id),
                filters=filters,
                created_at=last.created_at,
                membership_id=UUID(last.membership_id),
            ).encode()
        return MemberPage(members=members, next_cursor=next_cursor)
