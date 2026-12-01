import sqlite3
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.identity.models import ActiveSession
from shenban.product.organizations.access import OrganizationAccess
from shenban.product.organizations.invitations.listing.models import InvitationFilters
from shenban.product.organizations.invitations.listing.paging import InvitationCursor, InvitationPage, decode_cursor
from shenban.product.organizations.invitations.store import current_view, invitation_from_row
from shenban.product.organizations.members.service import ROLE_LABELS


class MemberInvitationListing:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock = access.settings, access.clock
        self.authority = OrganizationAccess(access.identities)

    def list(
        self,
        session: ActiveSession,
        org_id: str | None,
        filters: InvitationFilters,
        *,
        limit: int = 20,
        cursor: str | None = None,
    ) -> InvitationPage:
        with connect(self.settings) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            now = self.clock()
            member = self.authority.require(connection, session, now, "members.read", org_id)
            position = decode_cursor(cursor, session.identity.user_id, member.org_id, filters)
            timestamp = position.created_at.timestamp() if position else None
            invitation_id = str(position.invitation_id) if position else None
            roles = tuple(role.value for role, label in ROLE_LABELS.items() if filters.q in label)
            placeholders = ",".join("?" for _ in roles) or "NULL"
            rows = connection.execute(
                "WITH invitations AS (SELECT i.*, CASE WHEN i.status = 'invited' AND i.expires_at <= ? "
                "THEN 'expired' ELSE i.status END AS effective_status FROM product_member_invitations i "
                "JOIN product_organizations o ON o.org_id = i.org_id AND o.data_origin = i.data_origin "
                "WHERE i.org_id = ?) "
                "SELECT * FROM invitations WHERE (? IS NULL OR role = ?) AND (? IS NULL OR effective_status = ?) "
                "AND (instr(name, ?) > 0 OR instr(role, lower(?)) > 0 "
                f"OR role IN ({placeholders})) "
                "AND (? IS NULL OR created_at < ? OR (created_at = ? AND invitation_id < ?)) "
                "ORDER BY created_at DESC, invitation_id DESC LIMIT ?",
                (
                    now.timestamp(),
                    member.org_id,
                    filters.role,
                    filters.role,
                    filters.status,
                    filters.status,
                    filters.q,
                    filters.q,
                    *roles,
                    timestamp,
                    timestamp,
                    timestamp,
                    invitation_id,
                    limit + 1,
                ),
            ).fetchall()
            invitations = tuple(current_view(invitation_from_row(row).view, now) for row in rows[:limit])
        next_cursor = None
        if len(rows) > limit and invitations:
            last = invitations[-1]
            next_cursor = InvitationCursor(
                actor_id=UUID(session.identity.user_id),
                org_id=UUID(member.org_id),
                filters=filters,
                created_at=last.created_at,
                invitation_id=UUID(last.invitation_id),
            ).encode()
        return InvitationPage(invitations, next_cursor)
