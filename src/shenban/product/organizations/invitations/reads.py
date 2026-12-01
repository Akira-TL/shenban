from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.organizations.access import OrganizationAccess
from shenban.product.organizations.invitations.models import (
    MemberInvitation,
    MemberInvitationContext,
    MemberInvitationOperation,
)
from shenban.product.organizations.invitations.policy import MemberInvitationAuthority
from shenban.product.organizations.invitations.store import current_view, read_invitation


class MemberInvitationReads:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        self.authority = OrganizationAccess(self.identities)
        self.policies = MemberInvitationAuthority(self.settings, self.clock)

    def context(self, session: ActiveSession, org_id: str | None) -> MemberInvitationContext:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            member = self.authority.require(connection, session, now, "members.invite", org_id)
            identity = self.identities.identity(connection, session.identity.user_id, now=now)
            row = connection.execute(
                "SELECT data_origin FROM product_organizations WHERE org_id = ?", (member.org_id,)
            ).fetchone()
        context = self.policies.context(identity, member, row[0])
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            current = self.authority.require(connection, session, self.clock(), "members.invite", member.org_id)
            if current != member:
                raise ProductError(
                    409, "REVISION_CONFLICT", "机构权限已有变化，请重新读取", current_revision=current.revision
                )
            latest_origin = connection.execute(
                "SELECT data_origin FROM product_organizations WHERE org_id = ?", (member.org_id,)
            ).fetchone()
            latest_identity = self.identities.identity(connection, session.identity.user_id, now=self.clock())
            if (
                latest_origin is None
                or latest_origin[0] != row[0]
                or latest_identity.verified_at != identity.verified_at
            ):
                raise ProductError(409, "STATE_TRANSITION_INVALID", "机构或身份核验状态已有变化，请重新读取")
        return context

    def invitation(self, session: ActiveSession, org_id: str | None, invitation_id: str) -> MemberInvitation:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            member = self.authority.require(connection, session, now, "members.read", org_id)
            record = read_invitation(connection, invitation_id, org_id=member.org_id)
            origin = connection.execute(
                "SELECT data_origin FROM product_organizations WHERE org_id = ?", (member.org_id,)
            ).fetchone()
            if (
                origin is None
                or origin[0] != record.view.data_origin
                or record.view.target_id != member.org_id
                or (record.view.data_origin == "synthetic" and not self.settings.allow_synthetic_data)
            ):
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可读取的机构邀请")
            return current_view(record.view, now)

    def operation(self, session: ActiveSession, org_id: str, operation_id: str) -> MemberInvitationOperation:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            member = self.authority.require(connection, session, self.clock(), "members.read", org_id)
            row = connection.execute(
                "SELECT resource_id, result_json FROM product_member_invitation_operations "
                "WHERE actor_id = ? AND org_id = ? AND kind IN ('create', 'revoke') AND operation_id = ?",
                (session.identity.user_id, member.org_id, operation_id),
            ).fetchone()
            if row is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的邀请操作")
            snapshot = MemberInvitation.model_validate_json(row[1])
            record = read_invitation(connection, str(row[0]), org_id=member.org_id)
            origin = connection.execute(
                "SELECT data_origin FROM product_organizations WHERE org_id = ?", (member.org_id,)
            ).fetchone()
            if (
                origin is None
                or origin[0] != snapshot.data_origin
                or record.view.data_origin != snapshot.data_origin
                or record.view.invitation_id != snapshot.invitation_id
                or snapshot.target_id != member.org_id
                or (snapshot.data_origin == "synthetic" and not self.settings.allow_synthetic_data)
            ):
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的邀请操作")
            return MemberInvitationOperation(operation_id=operation_id, org_id=member.org_id, result=snapshot)
