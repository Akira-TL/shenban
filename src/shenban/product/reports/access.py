import sqlite3
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess, GrantPermit
from shenban.product.grants.models import DataOrigin
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.reports.source import missing


@dataclass(frozen=True)
class ReportScope:
    identity: IdentityView
    child_id: UUID
    org_id: UUID | None
    now: datetime
    resource: ChildResource
    permit: GrantPermit


class ReportAccess:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.grants = GrantAccess(access.settings, access.clock)

    def read(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        child_id: UUID,
        org_id: UUID | None,
        report_org: UUID | None = None,
        resource_id: UUID | None = None,
    ) -> ReportScope:
        identity = self.access.identities.current_identity(conn, session, self.access.clock())
        return self.read_identity(conn, identity, child_id, org_id, report_org, resource_id)

    def read_identity(
        self,
        conn: sqlite3.Connection,
        identity: IdentityView,
        child_id: UUID,
        org_id: UUID | None,
        report_org: UUID | None = None,
        resource_id: UUID | None = None,
    ) -> ReportScope:
        now = self.access.clock()
        if Role.CHILD in identity.roles or (org_id is None and Role.GUARDIAN not in identity.roles):
            raise self.grants.denied()
        if org_id is not None and report_org is not None and org_id != report_org:
            raise missing()
        child = conn.execute(
            "SELECT data_origin FROM product_children WHERE child_id=? AND status='active'", (str(child_id),)
        ).fetchone()
        if child is None:
            raise missing()
        origin: DataOrigin = "synthetic" if child[0] == "synthetic" else "real"
        resource = ChildResource(str(resource_id or child_id), str(child_id), origin, True)
        permit = self.grants.for_identity(
            conn,
            identity,
            resource,
            "report.read",
            "service",
            str(org_id) if org_id is not None else None,
            organization_only=org_id is not None,
        )
        require_open(conn, str(child_id))
        return ReportScope(identity, child_id, org_id, now, resource, permit)

    def require_editor(self, conn: sqlite3.Connection, scope: ReportScope) -> UUID:
        org = scope.org_id
        if org is None:
            raise self.grants.denied()
        self.grants.for_identity(
            conn,
            scope.identity,
            scope.resource,
            "assessment.write",
            "service",
            str(org),
            organization_only=True,
        )
        return org

    def can_edit(self, conn: sqlite3.Connection, scope: ReportScope) -> bool:
        if scope.org_id is None:
            return False
        try:
            self.require_editor(conn, scope)
        except ProductError as error:
            if error.status not in (401, 403, 404, 409, 503):
                raise
            return False
        return True
