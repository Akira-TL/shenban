from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from shenban.product.database import connect
from shenban.product.families.invitations.models import PreparedFamilyInvitee
from shenban.product.identity.models import Role

from .support import AcceptanceCase, ControlledFamilyProof


class FamilyAcceptanceBoundaryTests(AcceptanceCase):
    def test_wrong_actor_token_csrf_and_unknown_proof_do_not_consume_the_invitation(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()
        wrong_actor = self.family.post(
            self.accept_path(invitation.invitation_id),
            json=body.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(wrong_actor.status_code, 403, wrong_actor.text)
        self.assertNotIn(self.owner.child.nickname, wrong_actor.text)
        self.assertEqual(
            self.submit(invitation.invitation_id, body.model_copy(update={"token": "x" * 43})).status_code, 404
        )
        self.assertEqual(
            self.submit(
                invitation.invitation_id, body.model_copy(update={"identity_proof_ref": "unissued-family-proof"})
            ).status_code,
            403,
        )
        no_csrf = self.recipient.post(
            self.accept_path(invitation.invitation_id),
            json=body.model_dump(mode="json", by_alias=True),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(no_csrf.status_code, 403)
        self.assertEqual(self.acceptance_counts(), counts)
        self.accepted(invitation.invitation_id, body)

    def test_child_identity_and_disabled_synthetic_source_fail_closed(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()
        with connect(self.settings) as connection:
            connection.execute("INSERT INTO identity_roles VALUES (?, ?)", (self.receiver.user_id, Role.CHILD.value))
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 403, response.text)
        with connect(self.settings) as connection:
            connection.execute(
                "DELETE FROM identity_roles WHERE user_id = ? AND role = 'child'", (self.receiver.user_id,)
            )
        with self.client_for_settings(replace(self.settings, allow_synthetic_data=False)) as client:
            client.cookies.update(self.recipient.cookies)
            response = client.post(
                self.accept_path(invitation.invitation_id),
                json=body.model_dump(mode="json", by_alias=True),
                headers=self.headers(),
            )
            self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self.acceptance_counts(), counts)

    def test_exact_expiry_returns_gone_and_revoked_pending_invitation_cannot_accept(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()
        self.now = invitation.expires_at
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 410, response.text)
        self.assertEqual(self.acceptance_counts(), counts)
        self.now -= timedelta(minutes=10)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_family_invitations SET status = 'revoked', revision = revision + 1 "
                "WHERE invitation_id = ?",
                (invitation.invitation_id,),
            )
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.acceptance_counts(), counts)

    def test_version_or_same_version_policy_content_drift_rejects_without_new_facts(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()
        self.acceptance_network.policy_suffix = "v2"
        self.assertEqual(self.submit(invitation.invitation_id, body).status_code, 409)
        self.acceptance_network.policy_suffix = "v1"
        self.acceptance_network.actions = ("child.read", "plan.read", "progress.read")
        self.assertEqual(self.submit(invitation.invitation_id, body).status_code, 409)
        self.assertEqual(self.acceptance_counts(), counts)

    def test_expired_proof_and_proof_bound_to_another_invitation_are_rejected(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        proof = self.acceptance_network.proofs[body.identity_proof_ref]
        counts = self.acceptance_counts()
        self.acceptance_network.proofs[body.identity_proof_ref] = ControlledFamilyProof(
            proof.invitation, proof.recipient_id, self.now
        )
        self.assertEqual(self.submit(invitation.invitation_id, body).status_code, 403)
        self.acceptance_network.proofs[body.identity_proof_ref] = ControlledFamilyProof(
            proof.invitation.model_copy(update={"invitation_id": uuid4()}), proof.recipient_id, proof.valid_until
        )
        self.assertEqual(self.submit(invitation.invitation_id, body).status_code, 403)
        self.assertEqual(self.acceptance_counts(), counts)

    def test_original_preparation_cannot_be_changed_without_its_authentication_value(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()
        with connect(self.settings) as connection:
            original = connection.execute(
                "SELECT prepared_json FROM product_family_invitations WHERE invitation_id = ?",
                (invitation.invitation_id,),
            ).fetchone()[0]
            prepared = PreparedFamilyInvitee.model_validate_json(original)
            changed = prepared.model_copy(update={"recipient_ref": "controlled-tampered-recipient"})
            connection.execute("DROP TRIGGER product_family_invitation_binding_immutable")
            connection.execute(
                "UPDATE product_family_invitations SET prepared_json = ? WHERE invitation_id = ?",
                (changed.model_dump_json(by_alias=True), invitation.invitation_id),
            )
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self.acceptance_counts(), counts)
        self.assertNotIn("families/verify", self.acceptance_network.calls)
