import sqlite3
from datetime import UTC, datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.audits.models import AuditFilters, AuditView
from shenban.product.audits.paging import AuditCursor, AuditPage, decode_cursor
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.organizations.access import OrganizationAccess


def audit_from_row(row: sqlite3.Row) -> AuditView:
    try:
        return AuditView(
            audit_id=row["audit_id"],
            actor_id=row["actor_id"],
            org_id=row["org_id"],
            child_id=row["child_id"],
            resource_type=row["resource_type"],
            resource_id=row["resource_id"],
            action=row["action"],
            diff=AuditDiff.model_validate_json(row["diff"]),
            purpose=row["purpose"],
            request_id=row["request_id"],
            server_time=datetime.fromtimestamp(row["server_time"], UTC),
            result=row["result"],
        )
    except (ValueError, OverflowError, OSError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "当前审计记录暂时无法读取，请联系维护人员核对") from None


class AuditService:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock = access.settings, access.clock
        self.authority = OrganizationAccess(access.identities)

    def list(
        self,
        session: ActiveSession,
        org_id: str | None,
        filters: AuditFilters,
        *,
        limit: int = 20,
        cursor: str | None = None,
    ) -> AuditPage:
        filters.validate_period()
        with connect(self.settings) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            scope = self.authority.require(connection, session, self.clock(), "audit.read", org_id)
            position = decode_cursor(cursor, session.identity.user_id, scope.org_id, filters)
            timestamp = position.server_time.timestamp() if position else None
            audit_id = str(position.audit_id) if position else None
            resource_id = str(filters.resource_id) if filters.resource_id else None
            actor_id = str(filters.actor_id) if filters.actor_id else None
            start = filters.start.timestamp() if filters.start else None
            end = filters.end.timestamp() if filters.end else None
            rows = connection.execute(
                "SELECT * FROM product_audit_events WHERE org_id = ? "
                "AND (? IS NULL OR resource_id = ?) AND (? IS NULL OR actor_id = ?) "
                "AND (? IS NULL OR (server_time >= ? AND server_time < ?)) "
                "AND (? IS NULL OR server_time < ? OR (server_time = ? AND audit_id < ?)) "
                "ORDER BY server_time DESC, audit_id DESC LIMIT ?",
                (
                    scope.org_id,
                    resource_id,
                    resource_id,
                    actor_id,
                    actor_id,
                    start,
                    start,
                    end,
                    timestamp,
                    timestamp,
                    timestamp,
                    audit_id,
                    limit + 1,
                ),
            ).fetchall()
        events = tuple(audit_from_row(row) for row in rows[:limit])
        next_cursor = None
        if len(rows) > limit and events:
            last = events[-1]
            next_cursor = AuditCursor(
                requester_id=UUID(session.identity.user_id),
                org_id=UUID(scope.org_id),
                filters=filters,
                server_time=last.server_time,
                audit_id=UUID(last.audit_id),
            ).encode()
        return AuditPage(events=events, next_cursor=next_cursor)
