from sqlite3 import Connection
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, MembershipView, Role
from shenban.product.organization_groups.store import group_has_child, require_group
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member
from shenban.product.plans.permissions import PlanAccess, PlanPermissions


class BatchPermissions(PlanPermissions):
    def membership(
        self, conn: Connection, session: ActiveSession, org_id: str, *, write: bool = False
    ) -> MembershipView:
        now = self.clock()
        identity = self.grants.identities.current_identity(conn, session, now)
        member = next((item for item in identity.memberships if item.org_id == org_id), None)
        if (
            Role.CHILD in session.identity.roles
            or Role.CHILD in identity.roles
            or member is None
            or member.role not in (Role.COLLABORATOR, Role.TEACHER, Role.THERAPIST)
            or member.status != "active"
            or member.expires_at <= now
            or (write and "plan.write" not in member.actions)
            or not {"plan.read", "plan.write"}.intersection(member.actions)
        ):
            raise self.grants.denied()
        try:
            require_activation(conn, read_member(conn, org_id, member.membership_id, now), now)
        except ProductError:
            raise self.grants.denied() from None
        return member

    def target(
        self,
        conn: Connection,
        session: ActiveSession,
        org_id: str,
        group_id: UUID | None,
        child_id: UUID,
        *,
        write: bool = False,
    ) -> PlanAccess:
        member = self.membership(conn, session, org_id, write=write)
        if group_id is not None:
            require_group(conn, member, group_id)
            if not group_has_child(conn, org_id, group_id, str(child_id)):
                raise self.grants.denied()
        access = self.authorize(conn, session, child_id, org_id)
        if write and access.permit.scope != "plan.write":
            raise self.grants.denied()
        return access


class WithdrawalPermissions(BatchPermissions):
    group_id: UUID | None = None

    def authorize(
        self,
        conn: Connection,
        session: ActiveSession,
        child_id: UUID,
        org_id: str | None,
        *,
        write: bool = False,
    ) -> PlanAccess:
        if org_id is None:
            raise self.grants.denied()
        member = self.membership(conn, session, org_id, write=True)
        if self.group_id is not None:
            require_group(conn, member, self.group_id)
            if not group_has_child(conn, org_id, self.group_id, str(child_id)):
                raise self.grants.denied()
        return super().authorize(conn, session, child_id, org_id, write=write)
