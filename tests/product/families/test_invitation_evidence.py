from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.families.invitations.evidence import FamilyInvitationEvidence
from shenban.product.families.invitations.models import FamilyAcceptanceVerification, FamilyInvitationPolicy

from .authority_support import AuthorityCase, ControlledGateway


class FamilyInvitationEvidenceTests(AuthorityCase):
    def test_controlled_verified_evidence_is_bound_and_does_not_return_the_raw_proof(self) -> None:
        prepared = self.prepare()
        verifier = FamilyInvitationEvidence(self.settings, self.clock, transport=self.gateway)
        evidence = verifier.verify(self.inviter, self.recipient, prepared.binding, prepared, "controlled-private-proof")
        self.assertEqual(evidence.binding.invitation, prepared.binding)
        self.assertEqual(str(evidence.binding.acceptor_id), self.recipient.user_id)
        self.assertTrue(evidence.identity_matched)
        self.assertTrue(evidence.relationship_verified)
        self.assertEqual(len(evidence.proof_digest), 64)
        self.assertNotIn("controlled-private-proof", evidence.model_dump_json(by_alias=True))

    def test_a_guardian_role_does_not_allow_another_receiving_identity_or_channel(self) -> None:
        prepared = self.prepare()
        verifier = FamilyInvitationEvidence(self.settings, self.clock, transport=self.gateway)
        for recipient in (
            self.recipient.model_copy(update={"identity_subject": "another-receiver"}),
            self.recipient.model_copy(update={"identity_provider": "another-provider"}),
            self.recipient.model_copy(update={"identity_provider": "local_research"}),
            self.recipient.model_copy(update={"verified_at": None}),
        ):
            with self.subTest(recipient=recipient):
                with self.assertRaises(ProductError) as raised:
                    verifier.verify(self.inviter, recipient, prepared.binding, prepared, "controlled-private-proof")
                self.assertEqual(raised.exception.status, 403)

    def test_changed_invitation_child_family_or_primary_revision_cannot_reuse_preparation(self) -> None:
        prepared = self.prepare()
        verifier = FamilyInvitationEvidence(self.settings, self.clock, transport=self.gateway)
        for current in (
            prepared.binding.model_copy(update={"invitation_revision": 2}),
            prepared.binding.model_copy(update={"invitation_id": UUID(self.recipient.user_id)}),
            prepared.binding.model_copy(update={"expires_at": prepared.binding.expires_at + timedelta(minutes=1)}),
            prepared.binding.model_copy(update={"owner": self.owner.model_copy(update={"relationship_revision": 4})}),
            prepared.binding.model_copy(
                update={"owner": self.owner.model_copy(update={"child_id": UUID(self.recipient.user_id)})}
            ),
            prepared.binding.model_copy(
                update={"owner": self.owner.model_copy(update={"family_id": UUID(self.recipient.user_id)})}
            ),
        ):
            with self.subTest(current=current):
                with self.assertRaises(ProductError) as raised:
                    verifier.verify(self.inviter, self.recipient, current, prepared, "controlled-private-proof")
                self.assertEqual(raised.exception.status, 403)

    def test_the_local_preparation_receipt_cannot_be_forged_or_rebound(self) -> None:
        prepared = self.prepare()
        verifier = FamilyInvitationEvidence(self.settings, self.clock, transport=self.gateway)
        for changed in (
            prepared.model_copy(update={"recipient_ref": "another-recipient-reference"}),
            prepared.model_copy(update={"recipient_identity_hash": "f" * 64}),
            prepared.model_copy(update={"valid_until": prepared.valid_until + timedelta(hours=1)}),
            prepared.model_copy(update={"request_digest": "f" * 64}),
        ):
            with self.subTest(changed=changed):
                with self.assertRaises(ProductError) as raised:
                    verifier.verify(self.inviter, self.recipient, prepared.binding, changed, "controlled-private-proof")
                self.assertEqual(raised.exception.status, 403)

    def test_fresh_policy_version_or_content_change_requires_a_new_invitation_review(self) -> None:
        prepared = self.prepare()
        verifier = FamilyInvitationEvidence(self.settings, self.clock, transport=self.gateway)
        policies: tuple[FamilyInvitationPolicy, ...] = (
            self.context.policy.model_copy(update={"policy_version": "controlled-policy-v2"}),
            self.context.policy.model_copy(update={"approval_ref": "different-controlled-approval"}),
        )
        for policy in policies:
            with self.subTest(policy=policy):
                self.gateway.context_reply = self.context.model_copy(update={"policy": policy})
                with self.assertRaises(ProductError) as raised:
                    verifier.verify(
                        self.inviter, self.recipient, prepared.binding, prepared, "controlled-private-proof"
                    )
                self.assertEqual(raised.exception.status, 409)

    def test_identity_only_unapproved_expired_or_cross_origin_evidence_is_rejected(self) -> None:
        prepared = self.prepare()
        verifier = FamilyInvitationEvidence(self.settings, self.clock, transport=self.gateway)
        for field, value in (
            ("identity_matched", False),
            ("relationship_verified", False),
            ("provisional", True),
            ("approval_ref", None),
            ("valid_until", self.clock()),
            ("verified_at", self.clock() + timedelta(seconds=1)),
            ("data_origin", "synthetic"),
            ("identity_proof_ref", "a-different-private-proof"),
        ):
            with self.subTest(field=field):

                def changed(
                    evidence: FamilyAcceptanceVerification, field: str = field, value: object = value
                ) -> FamilyAcceptanceVerification:
                    return evidence.model_copy(update={field: value})

                self.gateway.verify_transform = changed
                with self.assertRaises(ProductError) as raised:
                    verifier.verify(
                        self.inviter, self.recipient, prepared.binding, prepared, "controlled-private-proof"
                    )
                self.assertEqual(raised.exception.status, 403)

    def test_verified_reply_must_echo_the_exact_invitation_and_receiving_actor(self) -> None:
        prepared = self.prepare()
        verifier = FamilyInvitationEvidence(self.settings, self.clock, transport=self.gateway)

        def changed(evidence: FamilyAcceptanceVerification) -> FamilyAcceptanceVerification:
            binding = evidence.binding.model_copy(update={"acceptor_id": self.owner.inviter_id})
            return evidence.model_copy(update={"binding": binding})

        self.gateway.verify_transform = changed
        with self.assertRaises(ProductError) as raised:
            verifier.verify(self.inviter, self.recipient, prepared.binding, prepared, "controlled-private-proof")
        self.assertEqual(raised.exception.status, 403)

    def test_explicit_synthetic_flow_stays_bound_to_local_accounts_and_synthetic_origin(self) -> None:
        settings = replace(self.settings, allow_synthetic_data=True)
        inviter = self.inviter.model_copy(
            update={
                "identity_provider": "local_research",
                "identity_subject": self.inviter.user_id,
                "verified_at": None,
            }
        )
        recipient = self.recipient.model_copy(
            update={
                "identity_provider": "local_research",
                "identity_subject": self.recipient.user_id,
                "verified_at": None,
            }
        )
        owner = self.owner.model_copy(
            update={
                "identity_provider": "local_research",
                "identity_subject": self.inviter.user_id,
                "data_origin": "synthetic",
            }
        )
        context = self.context.model_copy(
            update={
                "binding": owner,
                "policy": self.context.policy.model_copy(
                    update={"data_origin": "synthetic", "provisional": True, "approval_ref": None, "approved_at": None}
                ),
            }
        )
        gateway = ControlledGateway(self.clock, context, recipient)
        verifier = FamilyInvitationEvidence(settings, self.clock, transport=gateway)
        prepared = verifier.authority.prepare(
            inviter,
            owner,
            verifier.authority.context(inviter, owner),
            self.assignment,
            f"local_research:{recipient.user_id}",
            invitation_id=self.invitation_id,
            invitation_revision=1,
        )
        evidence = verifier.verify(inviter, recipient, prepared.binding, prepared, "controlled-local-proof")
        self.assertEqual((evidence.data_origin, evidence.binding.identity_provider), ("synthetic", "local_research"))

    def test_expiry_during_the_external_verification_does_not_return_acceptance_evidence(self) -> None:
        prepared = self.prepare()
        verifier = FamilyInvitationEvidence(self.settings, self.clock, transport=self.gateway)

        def delayed(evidence: FamilyAcceptanceVerification) -> FamilyAcceptanceVerification:
            self.clock.current = evidence.valid_until
            return evidence

        self.gateway.verify_transform = delayed
        with self.assertRaises(ProductError) as raised:
            verifier.verify(self.inviter, self.recipient, prepared.binding, prepared, "controlled-private-proof")
        self.assertEqual(raised.exception.status, 403)
