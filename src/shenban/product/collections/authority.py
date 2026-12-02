import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import (
    ActivityAuthority,
    ChildActivity,
    bound_authority,
    guardian_authority,
    principal_child,
)
from shenban.product.children.age import age_in_timezone
from shenban.product.children.models import ConsentPurpose
from shenban.product.collections.plans.models import PlanKind
from shenban.product.errors import ProductError
from shenban.product.grants.consents import current_consents
from shenban.product.grants.models import PurposeConsent
from shenban.product.identity.models import ActiveSession


def purpose_for(kind: PlanKind) -> ConsentPurpose:
    return "recognition_adaptation" if kind == "recognition" else "voice_synthesis"


def denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "所选儿童和采集用途当前无有效授权。")


def age_for(connection: sqlite3.Connection, activity: ChildActivity, now: datetime) -> int:
    facts = connection.execute(
        "SELECT birth_date,age_years FROM product_children WHERE child_id=? AND owner_family_id=? AND data_origin=?",
        (activity.child_id, activity.family_id, activity.data_origin),
    ).fetchone()
    if facts is None:
        raise denied()
    birth, years = facts
    try:
        if birth is not None:
            years = age_in_timezone(date.fromisoformat(birth), now, activity.timezone)
    except (ValueError, TypeError):
        years = None
    if not isinstance(years, int) or years < 0:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "当前儿童的适用年龄无法核对。")
    return years


@dataclass(frozen=True)
class CollectionScope:
    workspace: ActivityAuthority
    age_years: int
    consents: tuple[PurposeConsent, ...]

    def consent(self, kind: PlanKind) -> UUID | None:
        purpose = purpose_for(kind)
        active = next((item for item in self.consents if item.purpose == purpose), None)
        return UUID(active.consent_id) if active is not None else None


def scope_for(
    connection: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    child_id: UUID,
    now: datetime,
) -> CollectionScope:
    child = str(child_id)
    identity = access.identities.current_identity(connection, session, now)
    principal = principal_child(connection, identity.user_id)
    if principal is None:
        workspace = guardian_authority(connection, access.settings, identity, child, identity.user_id, now)
    elif principal == child:
        workspace = bound_authority(connection, access.settings, access.identities, session, identity, child, now)
    else:
        raise denied()
    activity = workspace.activity
    consents = current_consents(connection, activity.primary_guardian_id, child, activity.data_origin, now)
    return CollectionScope(workspace, age_for(connection, activity, now), consents)
