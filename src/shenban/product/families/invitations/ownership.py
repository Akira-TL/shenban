import sqlite3
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.families.invitations.models import DataOrigin, FamilyOwnerBinding
from shenban.product.families.invitations.resources import FamilyInvitationRecord
from shenban.product.grants.ownership import require_owner
from shenban.product.identity.models import ActiveSession, IdentityView
from shenban.product.identity.store import IdentityStore
from shenban.product.invitations.keys import InvitationKeys


@dataclass(frozen=True)
class FamilyInvitationOwner:
    identity: IdentityView
    binding: FamilyOwnerBinding
    timezone: str


def require_family_owner(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    identities: IdentityStore,
    session: ActiveSession,
    child_id: str,
    now: datetime,
) -> FamilyInvitationOwner:
    owner = require_owner(connection, settings, identities, session, child_id, now)
    family = connection.execute(
        "SELECT f.family_id, f.timezone FROM product_families f "
        "JOIN product_children c ON c.owner_family_id = f.family_id WHERE c.child_id = ? AND f.primary_guardian_id = ?",
        (child_id, owner.identity.user_id),
    ).fetchone()
    if family is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前主监护人可管理的家庭邀请")
    binding = FamilyOwnerBinding(
        inviter_id=UUID(owner.identity.user_id),
        identity_provider=owner.identity.identity_provider,
        identity_subject=owner.identity.identity_subject,
        child_id=UUID(child_id),
        family_id=UUID(str(family[0])),
        relationship_id=UUID(owner.relationship_id),
        relationship_revision=owner.relationship_revision,
        relationship_role="primary",
        relationship_verified=True,
        data_origin=owner.data_origin,
    )
    return FamilyInvitationOwner(owner.identity, binding, str(family[1]))


def require_record_owner(owner: FamilyInvitationOwner, record: FamilyInvitationRecord) -> None:
    if (record.view.inviter_id, record.view.child_id, record.view.family_id, record.view.data_origin) != (
        owner.identity.user_id,
        str(owner.binding.child_id),
        str(owner.binding.family_id),
        owner.binding.data_origin,
    ):
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前主监护人可读取的家庭邀请")


def signing_keys(settings: ProductSettings, origin: DataOrigin) -> InvitationKeys:
    if not settings.invitation_signing_key:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭邀请密钥尚未就绪，请联系服务负责人")
    keys = InvitationKeys(settings, data_origin=origin)
    keys.key()
    return keys
