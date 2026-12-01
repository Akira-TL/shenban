import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.identity.models import IdentityView, MembershipView, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.organizations.invitations.models import InvitationAssignment, MemberInvitation
from shenban.product.organizations.invitations.store import InvitationRecord


def ready(record: InvitationRecord, now: datetime) -> None:
    if record.view.expires_at <= now or record.view.status == "expired":
        raise ProductError(410, "RESOURCE_EXPIRED", "机构邀请已过期，请联系管理员重新邀请")
    if record.view.status == "revoked":
        raise ProductError(410, "RESOURCE_EXPIRED", "机构邀请已撤销，请联系管理员")
    if record.view.status != "invited":
        raise ProductError(409, "STATE_TRANSITION_INVALID", "当前邀请状态不能继续接受")


def inviter_state(
    connection: sqlite3.Connection, record: InvitationRecord, identities: IdentityStore, now: datetime
) -> tuple[IdentityView, MembershipView]:
    row = connection.execute(
        "SELECT status, data_origin FROM product_organizations WHERE org_id = ?", (record.view.target_id,)
    ).fetchone()
    if row is None or row[0] != "active" or row[1] != record.view.data_origin:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "邀请所属机构状态已有变化，请联系管理员")
    try:
        identity = identities.identity(connection, record.view.inviter_id, now=now)
    except ProductError:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "邀请发起方权限已有变化，请联系机构重新邀请") from None
    member = next(
        (value for value in identity.memberships if value.membership_id == record.inviter_membership_id), None
    )
    if (
        member is None
        or member.org_id != record.view.target_id
        or member.role != Role.ADMIN
        or member.status != "active"
        or member.revision != record.inviter_membership_revision
        or "members.invite" not in member.actions
        or member.org_id not in member.resources
        or identity.identity_provider != record.inviter_provider
        or identity.identity_subject != record.inviter_subject
    ):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "邀请发起方权限已有变化，请联系机构重新邀请")
    return identity, member


def assignment(view: MemberInvitation) -> InvitationAssignment:
    return InvitationAssignment(
        role=view.role,
        resource_ids=tuple(UUID(value) for value in view.resource_ids),
        actions=view.scopes,
        expires_at=view.member_expires_at,
    )
