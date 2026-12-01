from uuid import UUID

from shenban.product.database import connect
from shenban.product.families.invitations.resources import CreateFamilyInvitation, FamilyInvitationContextView
from shenban.product.organizations.invitations.models import AcceptInvitation
from shenban.product.responses import ApiReply

from .support import AcceptanceCase, ControlledFamilyProof


class FamilyEvidenceConsumptionTests(AcceptanceCase):
    def test_one_proof_cannot_be_consumed_again_for_a_different_child_even_if_gateway_reissues_it(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        self.accepted(invitation.invitation_id, body)
        other_child = self.another_child()
        response = self.family.get(f"/api/v1/children/{other_child.child_id}/family-invitation-context")
        self.assertEqual(response.status_code, 200, response.text)
        context = ApiReply[FamilyInvitationContextView].model_validate_json(response.content).data
        if context.policy_version is None or context.policy_digest is None:
            raise AssertionError("受控第二儿童政策必须提供确切版本和摘要")
        another = self.create_invitation(
            CreateFamilyInvitation(
                child_id=UUID(other_child.child_id),
                invitee_contact=f"local_research:{self.receiver.user_id}",
                name="受控第二儿童共同监护",
                role="co_guardian",
                expires_at=invitation.expires_at,
                policy_version=context.policy_version,
                policy_digest=context.policy_digest,
            )
        ).data
        second_body = self.acceptance_body(another)
        proof = self.acceptance_network.proofs[second_body.identity_proof_ref]
        self.acceptance_network.proofs[body.identity_proof_ref] = ControlledFamilyProof(
            proof.invitation, proof.recipient_id, proof.valid_until
        )
        counts = self.acceptance_counts()
        response = self.submit(
            another.invitation_id, AcceptInvitation(token=second_body.token, identity_proof_ref=body.identity_proof_ref)
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.acceptance_counts(), counts)
        self.assertEqual(self.recipient.get(f"/api/v1/children/{other_child.child_id}").status_code, 404)
        with connect(self.settings) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT status, accepted_by, relationship_id FROM product_family_invitations "
                    "WHERE invitation_id = ?",
                    (another.invitation_id,),
                ).fetchone(),
                ("invited", None, None),
            )
        self.accepted(another.invitation_id, second_body)
