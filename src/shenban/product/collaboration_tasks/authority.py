import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import cast
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.collaboration_tasks.models import Assignee, ChildChoice, StaffRole
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess
from shenban.product.grants.models import DataOrigin, GrantScope
from shenban.product.identity.models import ActiveSession, IdentityView, MembershipView, Role
from shenban.product.organization_groups.store import group_has_child, organization_timezone, require_group
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member

TASK_READ = "collaboration.read"
TASK_WRITE = "collaboration.write"
STAFF_ROLES = (Role.COLLABORATOR, Role.TEACHER, Role.THERAPIST)
DATA_SCOPES: tuple[GrantScope, ...] = ("progress.read", "plan.read", "report.read", "plan.write", "assessment.write")


def denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "当前账号没有该机构的事项权限。")


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "当前机构及授权范围内没有可访问的事项或儿童。")


@dataclass(frozen=True)
class Scope:
    identity: IdentityView
    member: MembershipView
    origin: DataOrigin
    organization_name: str
    timezone: str
    today: date
    group_id: UUID | None

    @property
    def org_id(self) -> str:
        return self.member.org_id

    @property
    def can_write(self) -> bool:
        return TASK_WRITE in self.member.actions


class CollaborationAuthority:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.grants = GrantAccess(access.settings, access.clock)

    def active(
        self,
        connection: sqlite3.Connection,
        identity: IdentityView,
        organization: str,
        *,
        write: bool = False,
    ) -> MembershipView:
        now = self.access.clock()
        member = next((entry for entry in identity.memberships if entry.org_id == organization), None)
        if (
            Role.CHILD in identity.roles
            or member is None
            or member.status != "active"
            or member.role not in STAFF_ROLES
            or member.expires_at <= now
            or TASK_READ not in member.actions
            or (write and TASK_WRITE not in member.actions)
        ):
            raise denied()
        try:
            stored = read_member(connection, organization, member.membership_id, now)
            require_activation(connection, stored, now)
        except ProductError as error:
            if error.status in (403, 404, 409):
                raise denied() from None
            raise
        if (
            stored.view.revision != member.revision
            or (stored.data_origin == "synthetic") != (identity.identity_provider == "local_research")
            or (stored.data_origin == "real" and (identity.verified_at is None or identity.verified_at > now))
        ):
            raise denied()
        return member

    def scope(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        organization: UUID | None,
        group: UUID | None = None,
        *,
        write: bool = False,
    ) -> Scope:
        identity = self.access.identities.current_identity(connection, session, self.access.clock())
        if organization is None:
            choices = tuple(
                row.org_id
                for row in identity.memberships
                if row.role in STAFF_ROLES
                and row.status == "active"
                and TASK_READ in row.actions
                and (not write or TASK_WRITE in row.actions)
            )
            if not choices:
                raise denied()
            if len(choices) != 1:
                raise ProductError(422, "VALIDATION_FAILED", "请明确选择事项所在的机构。")
            selected = choices[0]
        else:
            selected = str(organization)
        member = self.active(connection, identity, selected, write=write)
        row = connection.execute(
            "SELECT name,data_origin FROM product_organizations WHERE org_id=? AND status='active'",
            (selected,),
        ).fetchone()
        if row is None:
            raise denied()
        if group is not None:
            require_group(connection, member, group)
        timezone = organization_timezone(connection, selected)
        return Scope(
            identity, member, row[1], row[0], timezone, self.access.clock().astimezone(ZoneInfo(timezone)).date(), group
        )

    def child_access(
        self,
        connection: sqlite3.Connection,
        identity: IdentityView,
        member: MembershipView,
        child: str,
        origin: DataOrigin,
    ) -> bool:
        resource = ChildResource(child, child, origin, True)
        unavailable = None
        for action in DATA_SCOPES:
            if action not in member.actions:
                continue
            try:
                self.grants.for_identity(
                    connection,
                    identity,
                    resource,
                    action,
                    "service",
                    member.org_id,
                    organization_only=True,
                )
                return True
            except ProductError as error:
                if error.status == 503:
                    unavailable = error
                elif error.status not in (403, 404):
                    raise
        if unavailable is not None:
            raise unavailable
        return False

    def child(self, connection: sqlite3.Connection, scope: Scope, identifier: UUID) -> ChildChoice | None:
        child = str(identifier)
        if scope.group_id is not None and not group_has_child(connection, scope.org_id, scope.group_id, child):
            return None
        row = connection.execute(
            "SELECT c.nickname FROM product_children c WHERE c.child_id=? AND c.data_origin=? AND c.status='active' "
            "AND NOT EXISTS (SELECT 1 FROM product_data_deletion_children d WHERE d.child_id=c.child_id)",
            (child, scope.origin),
        ).fetchone()
        if row is None or not self.child_access(connection, scope.identity, scope.member, child, scope.origin):
            return None
        return ChildChoice(child_id=identifier, nickname=row[0])

    def require_child(self, connection: sqlite3.Connection, scope: Scope, identifier: UUID) -> ChildChoice:
        child = self.child(connection, scope, identifier)
        if child is None:
            raise missing()
        return child

    def assignee(self, connection: sqlite3.Connection, scope: Scope, child: UUID, user: UUID) -> Assignee | None:
        try:
            identity = self.access.identities.identity(connection, str(user), now=self.access.clock())
            member = self.active(connection, identity, scope.org_id, write=True)
            if not self.child_access(connection, identity, member, str(child), scope.origin):
                return None
        except ProductError as error:
            if error.status in (401, 403, 404):
                return None
            raise
        return Assignee(user_id=user, display_name=identity.display_name, role=cast(StaffRole, member.role.value))
