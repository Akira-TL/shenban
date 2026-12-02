import sqlite3
from dataclasses import dataclass
from datetime import datetime

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin, GrantRecord
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.identity.store import IdentityStore

PRIMARY_CHILDREN = (
    "FROM product_children c JOIN product_families f ON f.family_id=c.owner_family_id "
    "JOIN guardian_children g ON g.child_id=c.child_id AND g.guardian_id=f.primary_guardian_id "
    "WHERE f.primary_guardian_id=? AND (? OR (c.status='active' AND g.archived_at IS NULL)) "
    "AND g.role='primary' AND g.status='verified' "
    "AND g.verified_at IS NOT NULL AND g.verified_at<=? AND (? OR c.data_origin='real')"
)


def primary_parameters(
    settings: ProductSettings, identity: IdentityView, now: datetime, include_archived: bool
) -> tuple[str, bool, float, bool]:
    if Role.GUARDIAN not in identity.roles:
        raise ProductError(403, "GRANT_DENIED", "当前身份没有监护授权管理权限")
    return identity.user_id, include_archived, now.timestamp(), settings.allow_synthetic_data


@dataclass(frozen=True)
class GrantOwner:
    identity: IdentityView
    child_id: str
    relationship_id: str
    relationship_revision: int
    data_origin: DataOrigin


def require_record_owner(owner: GrantOwner, record: GrantRecord) -> None:
    if (record.guardian_id, record.relationship_id, record.child_id, record.data_origin) != (
        owner.identity.user_id,
        owner.relationship_id,
        owner.child_id,
        owner.data_origin,
    ):
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前监护人可管理的对象授权")


def require_owner(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    identities: IdentityStore,
    session: ActiveSession,
    child_id: str,
    now: datetime,
    *,
    include_archived: bool = False,
) -> GrantOwner:
    identity = identities.current_identity(connection, session, now)
    return owner_scope(connection, settings, identity, child_id, now, include_archived=include_archived)


def owner_scope(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    identity: IdentityView,
    child_id: str,
    now: datetime,
    *,
    include_archived: bool = False,
) -> GrantOwner:
    parameters = primary_parameters(settings, identity, now, include_archived)
    row = connection.execute(
        "SELECT g.relationship_id,g.revision,c.data_origin " + PRIMARY_CHILDREN + " AND c.child_id=?",
        (*parameters, child_id),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前监护人可管理的儿童授权")
    origin: DataOrigin = "synthetic" if row[2] == "synthetic" else "real"
    return GrantOwner(identity, child_id, str(row[0]), int(row[1]), origin)
