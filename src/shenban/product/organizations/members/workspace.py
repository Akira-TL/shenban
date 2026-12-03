import base64
import binascii
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
from typing import cast
from uuid import UUID

from pydantic import AwareDatetime, ValidationError

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.organizations.access import OrganizationAccess
from shenban.product.organizations.members.models import MemberRole, MemberSummary, OrganizationChoice, RoleCount
from shenban.product.organizations.members.service import ROLE_LABELS
from shenban.product.organizations.mutations.store import has_verified_activation


class OrganizationCursor(ApiModel):
    actor_id: UUID
    created_at: AwareDatetime
    org_id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json(by_alias=True).encode()).decode().rstrip("=")


def decode_cursor(value: str | None, actor_id: str) -> OrganizationCursor | None:
    if value is None:
        return None
    try:
        if not value or len(value) > 2048:
            raise ValueError
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        position = OrganizationCursor.model_validate_json(decoded)
        if str(position.actor_id) != actor_id:
            raise ValueError
        return position
    except (ValueError, ValidationError, binascii.Error):
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "机构选择位置无效，请重新加载",
            (FieldError(field="cursor", code="INVALID_FIELD", message="位置与当前账号不一致"),),
        ) from None


@dataclass(frozen=True)
class OrganizationPage:
    organizations: tuple[OrganizationChoice, ...]
    next_cursor: str | None


class MemberWorkspace:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        self.authority = OrganizationAccess(access.identities)

    def organizations(self, session: ActiveSession, *, limit: int = 20, cursor: str | None = None) -> OrganizationPage:
        with connect(self.settings) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            now = self.clock()
            identity = self.identities.current_identity(connection, session, now)
            position = decode_cursor(cursor, identity.user_id)
            timestamp = position.created_at.timestamp() if position else None
            org_id = str(position.org_id) if position else None
            candidates = connection.execute(
                "SELECT o.*, m.membership_id, m.revision AS membership_revision, m.expires_at "
                "FROM product_organizations o JOIN product_memberships m ON m.org_id = o.org_id "
                "WHERE m.user_id = ? AND m.role = 'admin' AND m.status = 'active' AND m.expires_at > ? "
                "AND o.status = 'active' AND (? OR o.data_origin = 'real') "
                "AND EXISTS (SELECT 1 FROM json_each(m.actions_json) WHERE value = 'members.read') "
                "AND EXISTS (SELECT 1 FROM json_each(m.resources_json) WHERE value = o.org_id) "
                "AND (? IS NULL OR o.created_at < ? OR (o.created_at = ? AND o.org_id < ?)) "
                "ORDER BY o.created_at DESC, o.org_id DESC",
                (
                    identity.user_id,
                    now.timestamp(),
                    self.settings.allow_synthetic_data,
                    timestamp,
                    timestamp,
                    timestamp,
                    org_id,
                ),
            )
            rows = tuple(
                islice(
                    (
                        row
                        for row in candidates
                        if has_verified_activation(connection, row["org_id"], row["membership_id"], now)
                    ),
                    limit + 1,
                )
            )
        choices = tuple(
            OrganizationChoice(
                org_id=row["org_id"],
                name=row["name"],
                data_origin=row["data_origin"],
                membership_id=row["membership_id"],
                membership_revision=row["membership_revision"],
                expires_at=datetime.fromtimestamp(row["expires_at"], UTC),
            )
            for row in rows[:limit]
        )
        next_cursor = None
        if len(rows) > limit and choices:
            last = rows[limit - 1]
            next_cursor = OrganizationCursor(
                actor_id=UUID(identity.user_id),
                created_at=datetime.fromtimestamp(last["created_at"], UTC),
                org_id=UUID(last["org_id"]),
            ).encode()
        return OrganizationPage(choices, next_cursor)

    def summary(self, session: ActiveSession, org_id: str | None) -> MemberSummary:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            member = self.authority.require(connection, session, now, "members.read", org_id)
            total = connection.execute(
                "SELECT count(*) FROM product_memberships WHERE org_id = ?", (member.org_id,)
            ).fetchone()[0]
            rows = connection.execute(
                "SELECT m.role, count(*) FROM product_memberships m JOIN identity_users u ON u.user_id = m.user_id "
                "WHERE m.org_id = ? AND m.status = 'active' AND m.expires_at > ? AND u.status = 'active' "
                "AND m.activated_at IS NOT NULL AND m.activated_at <= ? GROUP BY m.role",
                (member.org_id, now.timestamp(), now.timestamp()),
            ).fetchall()
            pending = connection.execute(
                "SELECT count(*) FROM product_member_invitations i JOIN product_organizations o ON o.org_id = i.org_id "
                "AND o.data_origin = i.data_origin WHERE i.org_id = ? AND i.status = 'invited' AND i.expires_at > ?",
                (member.org_id, now.timestamp()),
            ).fetchone()[0]
        counts = {str(role): int(count) for role, count in rows}
        return MemberSummary(
            org_id=member.org_id,
            total_member_count=total,
            effective_member_count=sum(counts.values()),
            pending_invitation_count=pending,
            role_counts=tuple(
                RoleCount(role=cast(MemberRole, role.value), count=counts.get(role.value, 0)) for role in ROLE_LABELS
            ),
        )
