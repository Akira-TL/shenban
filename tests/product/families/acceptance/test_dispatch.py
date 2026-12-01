from datetime import timedelta
from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.invitations.models import CreatedMemberInvitation, CreateMemberInvitation
from shenban.product.responses import ApiReply

from .support import AcceptanceCase


class SharedInvitationDispatchTests(AcceptanceCase):
    def test_uuid_collision_between_real_stored_kinds_fails_closed_for_both_shared_routes(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        administrator = provision_identity(self.settings, "冲突边界受控管理员", (Role.ADMIN,), clock=self.clock)
        seeded = bootstrap_synthetic_organization(
            self.settings,
            "冲突边界合成机构",
            administrator.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=self.clock,
        )
        with self.client() as admin:
            response = admin.post(
                "/api/v1/session/login",
                json=LoginRequest(credential=administrator.credential).model_dump(by_alias=True),
            )
            self.assertEqual(response.status_code, 200, response.text)
            identity = IdentityResponse.model_validate_json(response.content)
            creation = CreateMemberInvitation(
                invitee_contact=f"local_research:{self.receiver.user_id}",
                name="冲突边界受控成员",
                role="teacher",
                resource_ids=(UUID(seeded.organization.org_id),),
                actions=(),
                expires_at=self.now + timedelta(hours=1),
            )
            response = admin.post(
                "/api/v1/ops/members",
                json=creation.model_dump(mode="json", by_alias=True),
                headers={
                    "X-CSRF-Token": identity.meta.csrf_token,
                    "Idempotency-Key": str(uuid4()),
                    "X-Organization-ID": seeded.organization.org_id,
                },
            )
            self.assertEqual(response.status_code, 201, response.text)
            member = ApiReply[CreatedMemberInvitation].model_validate_json(response.content).data
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_member_invitations SET invitation_id = ? WHERE invitation_id = ?",
                (invitation.invitation_id, member.invitation_id),
            )
        counts = self.acceptance_counts()
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 409, response.text)
        history = self.recipient.get(self.history_path(invitation.invitation_id, str(uuid4())))
        self.assertEqual(history.status_code, 409, history.text)
        self.assertEqual(self.acceptance_counts(), counts)
        with connect(self.settings) as connection:
            for table in ("product_member_invitations", "product_family_invitations"):
                self.assertEqual(
                    connection.execute(
                        f"SELECT status FROM {table} WHERE invitation_id = ?", (invitation.invitation_id,)
                    ).fetchone()[0],
                    "invited",
                )

    def test_client_target_or_role_cannot_select_a_different_acceptance_kind(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()
        response = self.recipient.post(
            self.accept_path(invitation.invitation_id),
            json={**body.model_dump(mode="json", by_alias=True), "targetType": "organization", "role": "primary"},
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.acceptance_counts(), counts)
        self.accepted(invitation.invitation_id, body)
