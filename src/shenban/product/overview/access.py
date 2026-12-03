import sqlite3
from dataclasses import dataclass
from datetime import datetime

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.plans.permissions import PlanPermissions


@dataclass(frozen=True)
class OverviewScope:
    actor_id: str
    organization_id: str | None
    timezone: str
    can_read_plan: bool


class OverviewAccess:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.grants = GrantAccess(access.settings, access.clock)
        self.plans = PlanPermissions(access)

    def authorize(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        child_id: str,
        org_id: str | None,
        now: datetime,
        *,
        include_plan: bool = True,
    ) -> OverviewScope:
        identity = self.access.identities.current_identity(conn, session, now)
        if Role.CHILD in identity.roles or Role.CHILD in session.identity.roles:
            raise self.grants.denied()
        if org_id is None:
            scope = guardian_authority(conn, self.access.settings, identity, child_id, identity.user_id, now)
            return OverviewScope(identity.user_id, None, scope.activity.timezone, include_plan)

        row = conn.execute(
            "SELECT c.data_origin, f.timezone FROM product_children c "
            "JOIN product_families f ON f.family_id=c.owner_family_id "
            "WHERE c.child_id=? AND c.status='active'",
            (child_id,),
        ).fetchone()
        if row is None:
            raise self.grants.denied()
        resource = ChildResource(child_id, child_id, row["data_origin"], True)
        self.grants.for_identity(conn, identity, resource, "progress.read", "service", org_id, organization_only=True)
        if not include_plan:
            return OverviewScope(identity.user_id, org_id, row["timezone"], False)
        try:
            self.plans.organization(conn, identity, resource, org_id, write=False)
        except ProductError as error:
            if error.status not in (403, 404):
                raise
            can_read_plan = False
        else:
            can_read_plan = True
        return OverviewScope(identity.user_id, org_id, row["timezone"], can_read_plan)
