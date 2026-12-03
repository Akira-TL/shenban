import sqlite3
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import Request

from shenban.product.errors import FieldError, ProductError
from shenban.product.identity.models import ActiveSession, MembershipView, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.organizations.mutations.store import has_verified_activation

OrganizationAction = Literal["members.read", "members.invite", "members.update", "audit.read"]


def organization_selection(request: Request, selected: UUID | None) -> str | None:
    if len(request.headers.getlist("x-organization-id")) > 1:
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "一次请求只能选择一个机构",
            (FieldError(field="X-Organization-ID", code="INVALID_FIELD", message="请重新选择唯一的机构"),),
        )
    return str(selected) if selected is not None else None


class OrganizationAccess:
    def __init__(self, identities: IdentityStore) -> None:
        self.identities = identities

    def require(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        now: datetime,
        action: OrganizationAction,
        org_id: str | None,
    ) -> MembershipView:
        self.identities.assert_current(connection, session, now, Role.ADMIN)
        identity = self.identities.identity(connection, session.identity.user_id, now=now)
        candidates = tuple(
            member
            for member in identity.memberships
            if member.role == Role.ADMIN
            and member.status == "active"
            and action in member.actions
            and member.org_id in member.resources
            and (org_id is None or member.org_id == org_id)
            and has_verified_activation(connection, member.org_id, member.membership_id, now)
        )
        if org_id is not None:
            if not candidates:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可管理的机构范围")
            return candidates[0]
        if not candidates:
            raise ProductError(403, "GRANT_DENIED", "当前账号没有有效的机构管理范围")
        if len(candidates) != 1:
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "请选择本次管理的机构",
                (FieldError(field="X-Organization-ID", code="REQUIRED", message="请从当前可用机构中明确选择"),),
            )
        return candidates[0]
