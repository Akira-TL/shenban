import hmac
import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.families.invitations.models import (
    FamilyInvitationAssignment,
    FamilyInvitationContext,
    FamilyOwnerBinding,
)
from shenban.product.families.invitations.ownership import signing_keys
from shenban.product.families.invitations.policy import (
    FamilyInvitationAuthority,
    denied,
    identity_hash,
    policy_digest,
    receipt_payload,
    validate_identity,
)
from shenban.product.families.invitations.resources import FamilyInvitationRecord
from shenban.product.grants.ownership import owner_scope
from shenban.product.identity.models import IdentityView
from shenban.product.identity.store import IdentityStore
from shenban.product.invitations.keys import InvitationKeys


def recipient(
    settings: ProductSettings, identity: IdentityView, record: FamilyInvitationRecord, token: str, now: datetime
) -> None:
    if not hmac.compare_digest(InvitationKeys.token_digest(token), record.token_digest):
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可接受的家庭邀请")
    validate_identity(identity, record.view.data_origin, settings, now)
    prepared = record.prepared
    keys = signing_keys(settings, record.view.data_origin)
    if (
        identity.user_id == record.view.inviter_id
        or not hmac.compare_digest(
            prepared.recipient_identity_hash,
            identity_hash(keys, prepared.binding.owner, identity.identity_provider, identity.identity_subject),
        )
        or not hmac.compare_digest(
            prepared.request_digest, keys.request(prepared.binding.model_dump_json(by_alias=True))
        )
        or not hmac.compare_digest(
            prepared.receipt_digest, keys.request(receipt_payload(prepared).model_dump_json(by_alias=True))
        )
    ):
        raise denied()


def ready(record: FamilyInvitationRecord, now: datetime) -> None:
    if record.view.status == "expired" or (record.view.status == "invited" and record.view.expires_at <= now):
        raise ProductError(410, "RESOURCE_EXPIRED", "家庭邀请已过期，请让主监护人重新邀请")
    if record.view.status != "invited":
        raise ProductError(409, "STATE_TRANSITION_INVALID", "家庭邀请已无法接受，请核对当前结果")
    if not record.prepared.prepared_at <= now < record.prepared.valid_until:
        raise denied()
    if record.view.revision != record.prepared.binding.invitation_revision:
        raise ProductError(409, "REVISION_CONFLICT", "家庭邀请已有变化，请重新核对")


def inviter_state(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    identities: IdentityStore,
    record: FamilyInvitationRecord,
    now: datetime,
) -> tuple[IdentityView, FamilyOwnerBinding]:
    inviter = identities.identity(connection, record.view.inviter_id, now=now)
    owner = owner_scope(connection, settings, inviter, record.view.child_id, now)
    family = connection.execute(
        "SELECT f.family_id FROM product_children c JOIN product_families f ON f.family_id = c.owner_family_id "
        "WHERE c.child_id = ? AND f.primary_guardian_id = ?",
        (record.view.child_id, inviter.user_id),
    ).fetchone()
    if family is None:
        raise denied()
    binding = FamilyOwnerBinding(
        inviter_id=UUID(inviter.user_id),
        identity_provider=inviter.identity_provider,
        identity_subject=inviter.identity_subject,
        child_id=UUID(owner.child_id),
        family_id=UUID(str(family[0])),
        relationship_id=UUID(owner.relationship_id),
        relationship_revision=owner.relationship_revision,
        relationship_role="primary",
        relationship_verified=True,
        data_origin=owner.data_origin,
    )
    if binding != record.prepared.binding.owner:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "家庭主监护关系已有变化，请重新邀请")
    return inviter, binding


def authorize(
    authority: FamilyInvitationAuthority,
    inviter: IdentityView,
    record: FamilyInvitationRecord,
    owner: FamilyOwnerBinding,
    context: FamilyInvitationContext,
) -> None:
    if context.policy.policy_version != record.view.policy_version or policy_digest(context.policy) != (
        record.view.policy_digest
    ):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "家庭邀请政策已有变化，请让主监护人重新邀请")
    rule = authority.authorize(
        inviter, owner, context, FamilyInvitationAssignment(role=record.view.role, expires_at=record.view.expires_at)
    )
    if "child.read" not in rule.actions or rule.actions != record.view.scopes:
        raise ProductError(403, "GRANT_DENIED", "当前获准范围不支持建立可读取儿童档案的家庭关系，请联系主监护人")


def no_relationship(connection: sqlite3.Connection, identity: IdentityView, child_id: str) -> None:
    if (
        connection.execute(
            "SELECT 1 FROM guardian_children WHERE guardian_id = ? AND child_id = ?", (identity.user_id, child_id)
        ).fetchone()
        is not None
    ):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "当前账号已有该孩子的监护关系，请让主监护人核对关系状态")
