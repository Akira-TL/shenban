from shenban.product.database import connect
from shenban.product.families.invitation_acceptance.models import FamilyInvitationAccepted, RelationshipPermissionLimit
from shenban.product.families.invitations.resources import FamilyInvitationView
from shenban.product.identity.models import IdentityResponse, Role
from shenban.product.responses import ApiReply

from .support import AcceptanceCase


class FamilyInvitationAcceptanceTests(AcceptanceCase):
    def test_family_acceptance_creates_verified_relation_before_adding_guardian_role(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        before = self.recipient.get("/api/v1/me")
        self.assertEqual(before.status_code, 200)
        initial = IdentityResponse.model_validate_json(before.content)
        self.assertNotIn(Role.GUARDIAN.value, initial.data.roles)
        child_path = f"/api/v1/children/{self.owner.child.child_id}"
        self.assertEqual(self.recipient.get(child_path).status_code, 403)
        counts = self.acceptance_counts()
        self.advancing = True
        response = self.recipient.post(
            self.accept_path(invitation.invitation_id),
            json=body.model_dump(mode="json", by_alias=True),
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 200, "家庭接受应由真实邀请记录分派并持久提交")
        accepted = ApiReply[FamilyInvitationAccepted].model_validate_json(response.content)
        self.assertEqual(accepted.data.target_type, "family")
        self.assertEqual(accepted.data.child_id, self.owner.child.child_id)
        self.assertEqual(accepted.data.family_id, self.owner.child.owner_family_id)
        self.assertEqual(accepted.data.accepted_by, self.receiver.user_id)
        self.assertEqual(accepted.data.created_by, self.receiver.user_id)
        self.assertEqual(accepted.data.invitation_revision, 2)
        self.assertEqual(accepted.data.relationship_revision, 1)
        self.assertGreater(accepted.meta.server_time, accepted.data.updated_at)
        self.assertEqual(accepted.meta.revision, 2)
        self.assertEqual(accepted.meta.operation_id, accepted.data.operation_id)
        self.assert_public(response.text)
        after = self.acceptance_counts()
        self.assertEqual((after.acceptances, after.permissions, after.operations), (1, 1, 1))
        self.assertEqual(after.relationships, counts.relationships + 1)
        self.assertEqual(after.guardian_roles, 1)
        self.assertEqual((after.audits, after.outbox), (counts.audits + 2, counts.outbox + 2))
        self.assertEqual((after.grants, after.consents), (counts.grants, counts.consents))
        current_identity = IdentityResponse.model_validate_json(self.recipient.get("/api/v1/me").content)
        self.assertIn(Role.GUARDIAN, current_identity.data.roles)
        self.assertIn(self.owner.child.child_id, current_identity.data.guardian_child_ids)
        self.assertEqual(current_identity.data.memberships, ())
        self.assertEqual(self.recipient.get(child_path).status_code, 200)
        current = self.family.get(self.path(f"family-invitations/{invitation.invitation_id}"))
        self.assertEqual(current.status_code, 200, current.text)
        view = ApiReply[FamilyInvitationView].model_validate_json(current.content).data
        self.assertEqual(
            (view.status, view.relationship_id, view.created_by),
            ("accepted", accepted.data.relationship_id, self.owner.actor_id),
        )
        self.assertEqual(view.scopes, ("child.read", "progress.read"))
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT permission_json FROM product_family_relationship_permissions WHERE relationship_id = ?",
                (accepted.data.relationship_id,),
            ).fetchone()
            self.assertIsNotNone(row)
            permission = RelationshipPermissionLimit.model_validate_json(row[0])
            self.assertEqual(permission.actions, ("child.read", "progress.read"))
            self.assertEqual(permission.role, "co_guardian")
            self.assertEqual(permission.policy_digest, invitation.policy_digest)
        self.assertNotIn("families/send", self.acceptance_network.calls)

    def test_missing_explicit_child_read_cannot_be_replaced_by_the_co_guardian_label(self) -> None:
        self.acceptance_network.actions = ("progress.read",)
        invitation = self.invited()
        counts = self.acceptance_counts()
        response = self.submit(invitation.invitation_id, self.acceptance_body(invitation))
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self.acceptance_counts(), counts)
        self.assertNotIn("families/verify", self.acceptance_network.calls)
