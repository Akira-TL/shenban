from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from shenban.product.database import connect
from shenban.product.families.invitation_acceptance.models import FamilyInvitationAccepted
from shenban.product.families.relationships.models import RevokeFamilyRelationship
from shenban.product.responses import ApiReply

from .support import AcceptanceCase


class FamilyAcceptanceRecoveryTests(AcceptanceCase):
    def test_concurrent_old_and_new_keys_and_new_app_keep_one_relationship_and_evidence(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        key = str(uuid4())

        def submit(_: int) -> ApiReply[FamilyInvitationAccepted]:
            return self.accepted(invitation.invitation_id, body, key)

        with ThreadPoolExecutor(max_workers=3) as executor:
            receipts = list(executor.map(submit, range(3)))
        first = receipts[0].data
        self.assertTrue(all(receipt.data == first for receipt in receipts))
        counts = self.acceptance_counts()
        self.assertEqual(
            (counts.acceptances, counts.permissions, counts.operations, counts.guardian_roles), (1, 1, 1, 1)
        )
        verifies = self.acceptance_network.calls.count("families/verify")
        with self.client() as restored:
            restored.cookies.update(self.recipient.cookies)
            response = restored.post(
                self.accept_path(invitation.invitation_id),
                json=body.model_dump(mode="json", by_alias=True),
                headers=self.headers(key),
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(ApiReply[FamilyInvitationAccepted].model_validate_json(response.content).data, first)
        repeated = self.accepted(invitation.invitation_id, body)
        self.assertEqual(repeated.data.relationship_id, first.relationship_id)
        self.assertEqual(repeated.data.accepted_at, first.accepted_at)
        self.assertNotEqual(repeated.data.operation_id, first.operation_id)
        self.assertEqual(self.acceptance_network.calls.count("families/verify"), verifies)
        after = self.acceptance_counts()
        self.assertEqual(after.acceptances, counts.acceptances)
        self.assertEqual(after.relationships, counts.relationships)
        self.assertEqual((after.audits, after.outbox), (counts.audits, counts.outbox))
        self.assertEqual(after.operations, counts.operations + 1)
        self.assertEqual(
            self.submit(
                invitation.invitation_id, body.model_copy(update={"identity_proof_ref": "different-proof"}), key
            ).status_code,
            409,
        )
        self.assertEqual(self.acceptance_counts(), after)

    def test_revoked_relationship_cannot_be_restored_by_either_key_but_history_remains_readable(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        key = str(uuid4())
        accepted = self.accepted(invitation.invitation_id, body, key).data
        path = self.path(f"guardian-relationships/{accepted.relationship_id}/revoke")
        response = self.family.post(
            path,
            json=RevokeFamilyRelationship(reason="受控撤销共同监护", expected_revision=1).model_dump(by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        counts = self.acceptance_counts()
        for retry_key in (key, str(uuid4())):
            self.assertEqual(self.submit(invitation.invitation_id, body, retry_key).status_code, 409)
        self.assertEqual(self.acceptance_counts(), counts)
        self.assertEqual(self.recipient.get(f"/api/v1/children/{accepted.child_id}").status_code, 404)
        history = self.recipient.get(self.history_path(invitation.invitation_id, accepted.operation_id))
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(ApiReply[FamilyInvitationAccepted].model_validate_json(history.content).data, accepted)
        with connect(self.settings) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT status, revision FROM guardian_children WHERE relationship_id = ?",
                    (accepted.relationship_id,),
                ).fetchone(),
                ("revoked", 2),
            )

    def test_another_invitation_cannot_expand_or_restore_an_existing_relationship(self) -> None:
        original = self.invited()
        first = self.accepted(original.invitation_id, self.acceptance_body(original)).data
        invitation = self.invited()
        counts = self.acceptance_counts()
        self.assertEqual(self.submit(invitation.invitation_id, self.acceptance_body(invitation)).status_code, 409)
        self.assertEqual(self.acceptance_counts(), counts)
        with connect(self.settings) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT relationship_id, revision FROM guardian_children WHERE guardian_id = ? AND child_id = ?",
                    (self.receiver.user_id, first.child_id),
                ).fetchone(),
                (first.relationship_id, 1),
            )

    def test_history_is_bound_to_the_actor_invitation_and_original_operation(self) -> None:
        invitation = self.invited()
        accepted = self.accepted(invitation.invitation_id, self.acceptance_body(invitation)).data
        self.assertEqual(
            self.family.get(self.history_path(invitation.invitation_id, accepted.operation_id)).status_code, 404
        )
        self.assertEqual(self.recipient.get(self.history_path(str(uuid4()), accepted.operation_id)).status_code, 404)
        self.assertEqual(self.recipient.get(self.history_path(invitation.invitation_id, str(uuid4()))).status_code, 404)
        duplicate = self.recipient.get(
            self.history_path(invitation.invitation_id, accepted.operation_id)
            + f"&invitationId={invitation.invitation_id}"
        )
        self.assertEqual(duplicate.status_code, 422)
        counts = self.acceptance_counts()
        history = self.recipient.get(self.history_path(invitation.invitation_id, accepted.operation_id))
        self.assertEqual(history.status_code, 200, history.text)
        self.assert_public(history.text)
        self.assertEqual(self.acceptance_counts(), counts)
