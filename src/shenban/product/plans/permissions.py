import sqlite3
from dataclasses import dataclass
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess, GrantPermit
from shenban.product.grants.models import GrantScope
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.plans.models import EditorSource


@dataclass(frozen=True)
class PlanAccess:
    child: ChildResource
    nickname: str
    timezone: str
    permit: GrantPermit
    editor: EditorSource | None


class PlanPermissions:
    def __init__(self, access: ProductAccess) -> None:
        self.grants = GrantAccess(access.settings, access.clock)
        self.clock = access.clock

    def authorize(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        child_id: UUID,
        org_id: str | None,
        *,
        write: bool = False,
    ) -> PlanAccess:
        identity = self.grants.identities.current_identity(conn, session, self.clock())
        if Role.CHILD in identity.roles or Role.CHILD in session.identity.roles:
            raise self.grants.denied()
        row = conn.execute(
            "SELECT c.nickname,c.data_origin,f.timezone FROM product_children c "
            "JOIN product_families f ON c.owner_family_id=f.family_id WHERE c.child_id=? AND c.status='active'",
            (str(child_id),),
        ).fetchone()
        if row is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的儿童训练计划")
        child = ChildResource(str(child_id), str(child_id), row["data_origin"], True)
        if org_id is None:
            permit = self.grants.for_identity(conn, identity, child, "plan.write", "service", None)
            editor: EditorSource | None = "guardian"
        else:
            permit, editor = self.organization(conn, identity, child, org_id, write=write)
        self.grants.identities.current_identity(conn, session, self.clock())
        return PlanAccess(child, row["nickname"], row["timezone"], permit, editor)

    def recheck(self, conn: sqlite3.Connection, session: ActiveSession, access: PlanAccess) -> None:
        self.grants.require_task(conn, access.permit, access.child)
        self.grants.identities.current_identity(conn, session, self.clock())

    def organization(
        self,
        conn: sqlite3.Connection,
        identity: IdentityView,
        child: ChildResource,
        org_id: str,
        *,
        write: bool,
    ) -> tuple[GrantPermit, EditorSource | None]:
        member = next((item for item in identity.memberships if item.org_id == org_id), None)
        if member is None or (write and member.role != Role.THERAPIST):
            raise self.grants.denied()
        grant_ids = conn.execute(
            "SELECT grant_id FROM product_grants WHERE child_id=? AND status='active' "
            "AND ((subject_type='person' AND subject_id=?) OR (subject_type='organization' AND subject_id=?)) "
            "ORDER BY subject_type DESC",
            (child.child_id, identity.user_id, org_id),
        ).fetchall()
        scopes: tuple[GrantScope, ...] = ("plan.write",) if write else ("plan.write", "plan.read")
        unavailable: ProductError | None = None
        for scope in scopes:
            if scope not in member.actions:
                continue
            for row in grant_ids:
                try:
                    permit = self.grants.for_identity(
                        conn, identity, child, scope, "service", org_id, required_grant_id=row["grant_id"]
                    )
                except ProductError as error:
                    if error.status == 503:
                        unavailable = error
                    elif error.status != 403:
                        raise
                else:
                    return permit, "therapist" if scope == "plan.write" and member.role == Role.THERAPIST else None
        raise unavailable or self.grants.denied()
