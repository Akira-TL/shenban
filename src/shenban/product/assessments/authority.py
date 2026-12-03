import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.children.age import age_in_timezone
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess
from shenban.product.grants.models import DataOrigin
from shenban.product.identity.models import ActiveSession, IdentityView, Role


@dataclass(frozen=True)
class TherapistScope:
    identity: IdentityView
    org_id: UUID
    now: datetime


@dataclass(frozen=True)
class AssessmentChild:
    child_id: UUID
    age_years: int
    origin: DataOrigin


class AssessmentAuthority:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.grants = GrantAccess(access.settings, access.clock)

    def therapist(self, conn: sqlite3.Connection, session: ActiveSession, org_id: UUID) -> TherapistScope:
        now = self.access.clock()
        identity = self.access.identities.current_identity(conn, session, now)
        membership = next((member for member in identity.memberships if member.org_id == str(org_id)), None)
        if (
            Role.CHILD in identity.roles
            or membership is None
            or membership.role != Role.THERAPIST
            or membership.status != "active"
            or membership.expires_at <= now
            or "assessment.write" not in membership.actions
        ):
            raise self.grants.denied()
        return TherapistScope(identity, org_id, now)

    def child(
        self,
        conn: sqlite3.Connection,
        therapist: TherapistScope,
        child_id: UUID,
        resource_id: UUID | None = None,
    ) -> AssessmentChild:
        child_key = str(child_id)
        row = conn.execute(
            "SELECT c.data_origin,c.age_years,c.birth_date,f.timezone "
            "FROM product_children c JOIN product_families f ON f.family_id=c.owner_family_id "
            "WHERE c.child_id=? AND c.status='active'",
            (child_key,),
        ).fetchone()
        if row is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前机构可访问的儿童评估资料")
        origin: DataOrigin = "synthetic" if row["data_origin"] == "synthetic" else "real"
        resource = ChildResource(str(resource_id or child_id), child_key, origin, True)
        self.grants.for_identity(
            conn,
            therapist.identity,
            resource,
            "assessment.write",
            "service",
            str(therapist.org_id),
            organization_only=True,
        )
        require_open(conn, child_key)
        birth = row["birth_date"]
        age = age_in_timezone(date.fromisoformat(birth), therapist.now, row["timezone"]) if birth else row["age_years"]
        if not isinstance(age, int):
            raise ProductError(409, "STATE_TRANSITION_INVALID", "儿童年龄尚无法核对，不能判断量表适用范围")
        return AssessmentChild(child_id, age, origin)
