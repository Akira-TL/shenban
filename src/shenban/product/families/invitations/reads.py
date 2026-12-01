import base64
import binascii
import hmac
import sqlite3
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.families.invitations.ownership import (
    FamilyInvitationOwner,
    require_family_owner,
    require_record_owner,
    signing_keys,
)
from shenban.product.families.invitations.policy import FamilyInvitationAuthority, policy_digest
from shenban.product.families.invitations.resources import (
    FamilyInvitationContextView,
    FamilyInvitationCursor,
    FamilyInvitationFilters,
    FamilyInvitationOperation,
    FamilyInvitationPage,
    FamilyInvitationView,
    current_view,
    operation_view,
)
from shenban.product.families.invitations.schema import read_record
from shenban.product.identity.models import ActiveSession


class FamilyInvitationReads:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        self.authority = FamilyInvitationAuthority(self.settings, self.clock)

    def owner(self, connection: sqlite3.Connection, session: ActiveSession, child_id: str) -> FamilyInvitationOwner:
        return require_family_owner(connection, self.settings, self.identities, session, child_id, self.clock())

    def context(self, session: ActiveSession, child_id: str) -> FamilyInvitationContextView:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            owner = self.owner(connection, session, child_id)
        context = None
        timezone: str | None = owner.timezone
        reason = None
        try:
            try:
                ZoneInfo(owner.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                timezone = None
                raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭时区尚未核对，请重新读取家庭资料") from None
            context = self.authority.context(owner.identity, owner.binding)
        except ProductError as error:
            if error.status != 503:
                raise
            reason = error.message
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            current = self.owner(connection, session, child_id)
            if (
                current.binding != owner.binding
                or current.identity.verified_at != owner.identity.verified_at
                or current.timezone != owner.timezone
            ):
                raise ProductError(409, "REVISION_CONFLICT", "家庭监护事实已变化，请重新读取")
        return FamilyInvitationContextView(
            child_id=child_id,
            family_id=str(owner.binding.family_id),
            guardian_id=owner.identity.user_id,
            relationship_id=str(owner.binding.relationship_id),
            relationship_revision=owner.binding.relationship_revision,
            timezone=timezone,
            data_origin=owner.binding.data_origin,
            available=context is not None,
            policy_version=context.policy.policy_version if context else None,
            policy_digest=policy_digest(context.policy) if context else None,
            valid_until=context.policy.valid_until if context else None,
            provisional=context.policy.provisional if context else None,
            rules=context.policy.rules if context else (),
            reason=reason,
        )

    def invitation(self, session: ActiveSession, child_id: str, invitation_id: str) -> FamilyInvitationView:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            owner = self.owner(connection, session, child_id)
            record = read_record(connection, invitation_id, child_id=child_id, actor_id=owner.identity.user_id)
            require_record_owner(owner, record)
            return current_view(record, self.clock(), record.prepared.binding.owner == owner.binding)

    def operation(self, session: ActiveSession, child_id: str, operation_id: str) -> FamilyInvitationOperation:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            owner = self.owner(connection, session, child_id)
            row = connection.execute(
                "SELECT resource_id, result_json, actor_id FROM product_family_invitation_operations "
                "WHERE actor_id = ? AND child_id = ? AND kind = 'create' AND operation_id = ?",
                (owner.identity.user_id, child_id, operation_id),
            ).fetchone()
            if row is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前可读取的家庭邀请操作")
            record = read_record(connection, str(row[0]), child_id=child_id, actor_id=owner.identity.user_id)
            require_record_owner(owner, record)
            snapshot = operation_view(str(row[1]), str(row[2]), record.view.policy_digest)
            if (
                snapshot.invitation_id,
                snapshot.child_id,
                snapshot.family_id,
                snapshot.inviter_id,
                snapshot.data_origin,
            ) != (
                record.view.invitation_id,
                child_id,
                str(owner.binding.family_id),
                owner.identity.user_id,
                owner.binding.data_origin,
            ):
                raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭邀请操作资料无法核对，请重新读取")
            if snapshot.created_by != record.view.created_by:
                raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭邀请创建操作者事实无法核对，请重新读取")
            return FamilyInvitationOperation(operation_id=operation_id, child_id=child_id, result=snapshot)

    def cursor_scope(self, owner: FamilyInvitationOwner, filters: FamilyInvitationFilters, payload: str) -> str:
        return (
            "family-list-cursor-v1\0"
            + owner.binding.model_dump_json(by_alias=True)
            + "\0"
            + filters.model_dump_json(by_alias=True)
            + "\0"
            + payload
        )

    def decode(
        self, value: str | None, owner: FamilyInvitationOwner, filters: FamilyInvitationFilters
    ) -> FamilyInvitationCursor | None:
        if value is None:
            return None
        keys = signing_keys(self.settings, owner.binding.data_origin)
        try:
            if len(value) > 2048:
                raise ValueError
            encoded, signature = value.split(".")
            raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True).decode()
            if not hmac.compare_digest(
                signature.encode(), keys.request(self.cursor_scope(owner, filters, raw)).encode()
            ):
                raise ValueError
            return FamilyInvitationCursor.model_validate_json(raw, strict=True)
        except (ValueError, binascii.Error, UnicodeError):
            raise ProductError(422, "VALIDATION_FAILED", "列表位置与当前账号、孩子或筛选不一致，请重新读取") from None

    def list(
        self,
        session: ActiveSession,
        child_id: str,
        filters: FamilyInvitationFilters,
        *,
        limit: int = 20,
        cursor: str | None = None,
    ) -> FamilyInvitationPage:
        if not 1 <= limit <= 100:
            raise ProductError(422, "VALIDATION_FAILED", "每页数量应为1至100项")
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            owner = self.owner(connection, session, child_id)
            position = self.decode(cursor, owner, filters)
            where = ["inviter_id = ?", "child_id = ?", "family_id = ?", "data_origin = ?"]
            parameters: list[str | float | int] = [
                owner.identity.user_id,
                child_id,
                str(owner.binding.family_id),
                owner.binding.data_origin,
            ]
            if filters.q:
                where.append("instr(name, ?) > 0")
                parameters.append(filters.q)
            if filters.role:
                where.append("role = ?")
                parameters.append(filters.role)
            now = self.clock()
            if filters.status == "invited":
                where.append("status = 'invited' AND expires_at > ?")
                parameters.append(now.timestamp())
            elif filters.status == "expired":
                where.append("(status = 'expired' OR (status = 'invited' AND expires_at <= ?))")
                parameters.append(now.timestamp())
            elif filters.status:
                where.append("status = ?")
                parameters.append(filters.status)
            if position:
                where.append("(created_at < ? OR (created_at = ? AND invitation_id < ?))")
                parameters.extend(
                    (position.created_at.timestamp(), position.created_at.timestamp(), str(position.invitation_id))
                )
            parameters.append(limit + 1)
            rows = connection.execute(
                "SELECT invitation_id FROM product_family_invitations WHERE "
                + " AND ".join(where)
                + " ORDER BY created_at DESC, invitation_id DESC LIMIT ?",
                tuple(parameters),
            ).fetchall()
            views: list[FamilyInvitationView] = []
            for row in rows[:limit]:
                record = read_record(connection, str(row[0]), child_id=child_id, actor_id=owner.identity.user_id)
                require_record_owner(owner, record)
                views.append(current_view(record, now, record.prepared.binding.owner == owner.binding))
            next_cursor = None
            if len(rows) > limit and views:
                last = views[-1]
                payload = FamilyInvitationCursor(created_at=last.created_at, invitation_id=UUID(last.invitation_id))
                raw = payload.model_dump_json(by_alias=True)
                keys = signing_keys(self.settings, owner.binding.data_origin)
                next_cursor = (
                    base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
                    + "."
                    + keys.request(self.cursor_scope(owner, filters, raw))
                )
            return FamilyInvitationPage(tuple(views), next_cursor)
