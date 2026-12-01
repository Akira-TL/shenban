from dataclasses import replace
from datetime import timedelta

from shenban.product.database import connect
from shenban.product.families.invitations.models import FamilyAcceptanceQuery, FamilyAcceptanceVerification
from shenban.product.identity.models import LogoutRequest

from .support import AcceptanceCase


class FamilyAcceptanceRevalidationTests(AcceptanceCase):
    def test_both_identity_and_relationship_evidence_must_be_positive_and_exact(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()

        def identity_only(value: FamilyAcceptanceVerification) -> FamilyAcceptanceVerification:
            return value.model_copy(update={"relationship_verified": False})

        def relationship_only(value: FamilyAcceptanceVerification) -> FamilyAcceptanceVerification:
            return value.model_copy(update={"identity_matched": False})

        def different_subject(value: FamilyAcceptanceVerification) -> FamilyAcceptanceVerification:
            return value.model_copy(update={"binding": value.binding.model_copy(update={"identity_subject": "other"})})

        for transform in (identity_only, relationship_only, different_subject):
            with self.subTest(transform=transform.__name__):
                self.acceptance_network.verification_transform = transform
                response = self.submit(invitation.invitation_id, body)
                self.assertEqual(response.status_code, 403, response.text)
                self.assertEqual(self.acceptance_counts(), counts)

    def test_primary_relationship_changed_during_verification_blocks_commit(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()

        def change_primary(query: FamilyAcceptanceQuery) -> None:
            with connect(self.settings) as connection:
                connection.execute(
                    "UPDATE guardian_children SET revision = revision + 1 WHERE relationship_id = ?",
                    (str(query.binding.invitation.owner.relationship_id),),
                )

        self.acceptance_network.after_verify = change_primary
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.acceptance_counts(), counts)

    def test_invitation_revoked_via_real_route_during_verification_blocks_commit(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()

        def revoke(query: FamilyAcceptanceQuery) -> None:
            result = self.family.post(
                self.path(f"family-invitations/{query.binding.invitation.invitation_id}/revoke"),
                json={"expectedRevision": 1, "reason": "受控验证期间撤回"},
                headers=self.owner.headers(),
            )
            self.assertEqual(result.status_code, 200, result.text)

        self.acceptance_network.after_verify = revoke
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.acceptance_counts(), counts)

    def test_policy_changes_after_external_verification_are_rechecked(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()

        def change_policy(_: FamilyAcceptanceQuery) -> None:
            self.acceptance_network.actions = ("child.read", "plan.read", "progress.read")

        self.acceptance_network.after_verify = change_policy
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.acceptance_counts(), counts)

    def test_session_revoked_after_verification_is_not_accepted(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()

        def logout(_: FamilyAcceptanceQuery) -> None:
            result = self.recipient.post(
                "/api/v1/session/logout",
                json=LogoutRequest(session_id=self.recipient_session.meta.session_id).model_dump(by_alias=True),
                headers=self.headers(),
            )
            self.assertEqual(result.status_code, 204, result.text)

        self.acceptance_network.after_verify = logout
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(self.acceptance_counts(), counts)

    def test_evidence_expiring_while_waiting_and_missing_gateway_cannot_create_a_relation(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()

        def advance(_: FamilyAcceptanceQuery) -> None:
            self.now += timedelta(minutes=5)

        self.acceptance_network.after_verify = advance
        self.assertEqual(self.submit(invitation.invitation_id, body).status_code, 403)
        self.acceptance_network.after_verify = None
        with self.client_for_settings(replace(self.settings, guardian_gateway_url=None)) as client:
            client.cookies.update(self.recipient.cookies)
            response = client.post(
                self.accept_path(invitation.invitation_id),
                json=body.model_dump(mode="json", by_alias=True),
                headers=self.headers(),
            )
            self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.acceptance_counts(), counts)

    def test_audit_failure_rolls_back_consumption_invitation_relation_role_and_outbox(self) -> None:
        invitation = self.invited()
        body = self.acceptance_body(invitation)
        counts = self.acceptance_counts()
        with connect(self.settings) as connection:
            connection.execute(
                "CREATE TRIGGER controlled_family_acceptance_failure BEFORE INSERT ON product_audit_events "
                "WHEN NEW.action = 'family_invitation.accepted' "
                "BEGIN SELECT RAISE(ABORT, 'controlled audit failure'); END"
            )
        response = self.submit(invitation.invitation_id, body)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.acceptance_counts(), counts)
        with connect(self.settings) as connection:
            state = connection.execute(
                "SELECT status, revision, accepted_by, relationship_id "
                "FROM product_family_invitations WHERE invitation_id = ?",
                (invitation.invitation_id,),
            ).fetchone()
            self.assertEqual(state, ("invited", 1, None, None))
            connection.execute("DROP TRIGGER controlled_family_acceptance_failure")
        self.accepted(invitation.invitation_id, body)
