import hashlib
import sqlite3
from dataclasses import dataclass

from shenban.product.access import ProductAccess
from shenban.product.children.onboarding.service import require_key
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.organizations.access import OrganizationAccess
from shenban.product.organizations.invitations.inviter import ready
from shenban.product.organizations.invitations.models import MemberInvitation, RevokeInvitation
from shenban.product.organizations.invitations.store import audit, operation_id, read_invitation


@dataclass(frozen=True)
class InvitationRevocation:
    result: MemberInvitation
    operation_id: str


class MemberInvitationRevoker:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock = access.settings, access.clock
        self.authority = OrganizationAccess(access.identities)

    def revoke(
        self,
        session: ActiveSession,
        org_id: str | None,
        invitation_id: str,
        body: RevokeInvitation,
        key: str | None,
        request_id: str,
    ) -> InvitationRevocation:
        key = require_key(key)
        key_digest = hashlib.sha256(key.encode()).hexdigest()
        digest = hashlib.sha256((invitation_id + "/" + body.model_dump_json(by_alias=True)).encode()).hexdigest()
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                member = self.authority.require(connection, session, now, "members.invite", org_id)
                record = read_invitation(connection, invitation_id, org_id=member.org_id)
                origin = connection.execute(
                    "SELECT data_origin FROM product_organizations WHERE org_id = ?", (member.org_id,)
                ).fetchone()
                if origin is None or origin[0] != record.view.data_origin:
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可撤销的机构邀请")
                cached = connection.execute(
                    "SELECT request_digest, resource_id, operation_id, result_json "
                    "FROM product_member_invitation_operations "
                    "WHERE actor_id = ? AND org_id = ? AND kind = 'revoke' AND key_digest = ?",
                    (session.identity.user_id, member.org_id, key_digest),
                ).fetchone()
                if cached is not None:
                    if cached[0] != digest or cached[1] != invitation_id:
                        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的撤销内容")
                    return InvitationRevocation(MemberInvitation.model_validate_json(cached[3]), str(cached[2]))
                if record.view.revision != body.expected_revision:
                    raise ProductError(
                        409,
                        "REVISION_CONFLICT",
                        "邀请已有变化，请重新读取后确认撤销",
                        current_revision=record.view.revision,
                    )
                if record.view.status == "revoked":
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "当前邀请已撤销，不能再次撤销")
                ready(record, now)
                changed = connection.execute(
                    "UPDATE product_member_invitations SET status = 'revoked', revision = revision + 1, updated_at = ? "
                    "WHERE invitation_id = ? AND org_id = ? AND status = 'invited' AND revision = ? AND expires_at > ?",
                    (now.timestamp(), invitation_id, member.org_id, body.expected_revision, now.timestamp()),
                )
                if changed.rowcount != 1:
                    raise ProductError(409, "REVISION_CONFLICT", "邀请已有变化，请重新读取当前状态")
                operation = operation_id(key)
                view = read_invitation(connection, invitation_id, org_id=member.org_id).view
                connection.execute(
                    "INSERT INTO product_member_invitation_revocations VALUES (?, ?, ?, ?, ?)",
                    (invitation_id, session.identity.user_id, operation, body.reason, now.timestamp()),
                )
                audit(
                    connection,
                    session.identity.user_id,
                    member.org_id,
                    invitation_id,
                    "member_invitation.revoked",
                    ("status", "reason"),
                    view.revision,
                    request_id,
                    now,
                )
                connection.execute(
                    "INSERT INTO product_member_invitation_operations VALUES (?, ?, 'revoke', ?, ?, ?, ?, ?, ?)",
                    (
                        session.identity.user_id,
                        member.org_id,
                        invitation_id,
                        operation,
                        key_digest,
                        digest,
                        view.model_dump_json(by_alias=True),
                        now.timestamp(),
                    ),
                )
                return InvitationRevocation(view, operation)
        except sqlite3.IntegrityError:
            raise ProductError(
                409, "STATE_TRANSITION_INVALID", "撤销状态或提交标识已有变化，请先读取当前邀请"
            ) from None
