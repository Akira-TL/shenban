import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.families.invitations.models import CanonicalFamilyRecipient, FamilyOwnerBinding, FamilyRoleRule
from shenban.product.families.invitations.policy import FamilyInvitationAuthority, denied, unavailable
from shenban.product.gateway import GatewayTransport
from shenban.product.identity.models import IdentityView, Role

from .authority_support import AuthorityCase


class FamilyInvitationAuthorityTests(unittest.TestCase):
    def test_missing_configuration_cannot_provide_a_family_policy(self) -> None:
        now = datetime(2030, 1, 1, tzinfo=UTC)
        identity = IdentityView(
            user_id="11111111-1111-4111-8111-111111111111",
            identity_provider="controlled-guardian",
            identity_subject="controlled-inviter",
            display_name="受控边界发起者",
            verified_at=now - timedelta(days=1),
            roles=(Role.GUARDIAN,),
        )
        owner = FamilyOwnerBinding(
            inviter_id=UUID(identity.user_id),
            identity_provider=identity.identity_provider,
            identity_subject=identity.identity_subject,
            child_id=UUID("22222222-2222-4222-8222-222222222222"),
            family_id=UUID("33333333-3333-4333-8333-333333333333"),
            relationship_id=UUID("44444444-4444-4444-8444-444444444444"),
            relationship_revision=1,
            relationship_role="primary",
            relationship_verified=True,
            data_origin="real",
        )
        authority = FamilyInvitationAuthority(ProductSettings(database_path=Path("unused.sqlite3")), lambda: now)
        with self.assertRaises(ProductError) as raised:
            authority.context(identity, owner)
        self.assertEqual(raised.exception.status, 503)


class FamilyInvitationPolicyBoundaryTests(AuthorityCase):
    def test_cached_context_does_not_bypass_current_required_configuration(self) -> None:
        for settings in (
            replace(self.settings, guardian_gateway_url=None),
            replace(self.settings, guardian_gateway_token=None),
            replace(self.settings, invitation_signing_key=None),
        ):
            with self.subTest(settings=settings):
                authority = FamilyInvitationAuthority(settings, self.clock, transport=self.gateway)
                with self.assertRaises(ProductError) as raised:
                    authority.validate_context(self.inviter, self.owner, self.context, self.clock())
                self.assertEqual(raised.exception.status, 503)

    def test_controlled_approved_policy_binds_current_primary_and_explicit_actions(self) -> None:
        context = self.authority.context(self.inviter, self.owner)
        rule = self.authority.authorize(self.inviter, self.owner, context, self.assignment)
        self.assertEqual(context.binding, self.owner)
        self.assertEqual((rule.role, rule.actions), ("co_guardian", ("progress.read",)))
        self.assertEqual(self.gateway.calls, ["families/context"])

    def test_unapproved_provisional_or_expired_real_policy_is_closed(self) -> None:
        for policy in (
            self.context.policy.model_copy(update={"provisional": True}),
            self.context.policy.model_copy(update={"approval_ref": None}),
            self.context.policy.model_copy(update={"approved_at": None}),
            self.context.policy.model_copy(update={"approved_at": self.clock() + timedelta(seconds=1)}),
            self.context.policy.model_copy(update={"valid_until": self.clock()}),
            self.context.policy.model_copy(update={"rules": ()}),
            self.context.policy.model_copy(update={"available": False}),
        ):
            with self.subTest(policy=policy):
                self.gateway.context_reply = self.context.model_copy(update={"policy": policy})
                with self.assertRaises(ProductError) as raised:
                    self.authority.context(self.inviter, self.owner)
                self.assertEqual(raised.exception.status, 503)

    def test_gateway_policy_cannot_move_to_another_child_family_or_primary_revision(self) -> None:
        for owner in (
            self.owner.model_copy(update={"child_id": UUID(self.recipient.user_id)}),
            self.owner.model_copy(update={"family_id": UUID(self.recipient.user_id)}),
            self.owner.model_copy(update={"relationship_revision": 4}),
            self.owner.model_copy(update={"identity_subject": "another-subject"}),
        ):
            with self.subTest(owner=owner):
                self.gateway.context_reply = self.context.model_copy(update={"binding": owner})
                with self.assertRaises(ProductError) as raised:
                    self.authority.context(self.inviter, self.owner)
                self.assertEqual(raised.exception.status, 503)

    def test_role_labels_cannot_substitute_for_the_bound_inviter_or_real_identity(self) -> None:
        for identity in (
            self.inviter.model_copy(update={"user_id": self.recipient.user_id}),
            self.inviter.model_copy(update={"identity_subject": "another-subject"}),
            self.inviter.model_copy(update={"identity_provider": "local_research"}),
            self.inviter.model_copy(update={"verified_at": None}),
            self.inviter.model_copy(update={"status": "suspended"}),
        ):
            with self.subTest(identity=identity):
                with self.assertRaises(ProductError) as raised:
                    self.authority.context(identity, self.owner)
                self.assertEqual(raised.exception.status, 403)

    def test_policy_cannot_exceed_primary_actions_or_its_approved_expiry(self) -> None:
        context = self.context.model_copy(update={"assignable_actions": ()})
        with self.assertRaises(ProductError) as raised:
            self.authority.authorize(self.inviter, self.owner, context, self.assignment)
        self.assertEqual(raised.exception.status, 503)
        for expires in (self.clock(), self.clock() + timedelta(hours=1, seconds=1)):
            with self.subTest(expires=expires):
                with self.assertRaises(ProductError) as invalid:
                    self.authority.authorize(
                        self.inviter,
                        self.owner,
                        self.context,
                        self.assignment.model_copy(update={"expires_at": expires}),
                    )
                self.assertEqual(invalid.exception.status, 422)
        context = self.context.model_copy(
            update={
                "policy": self.context.policy.model_copy(update={"valid_until": self.clock() + timedelta(minutes=10)})
            }
        )
        with self.assertRaises(ProductError) as too_long:
            self.authority.authorize(self.inviter, self.owner, context, self.assignment)
        self.assertEqual(too_long.exception.status, 422)

    def test_preparation_seals_recipient_without_returning_contact_or_raw_identity(self) -> None:
        prepared = self.prepare()
        self.assertEqual(prepared.binding.owner, self.owner)
        self.assertEqual(
            (prepared.binding.invitation_id, prepared.binding.invitation_revision), (self.invitation_id, 1)
        )
        self.assertEqual(prepared.binding.role, "co_guardian")
        self.assertEqual(len(prepared.recipient_identity_hash), 64)
        self.assertEqual(len(prepared.receipt_digest), 64)
        self.assertNotIn("recipient@controlled.invalid", prepared.model_dump_json(by_alias=True))
        self.assertNotIn(self.recipient.identity_subject, prepared.model_dump_json(by_alias=True))
        self.assertEqual(self.gateway.calls, ["families/context", "families/prepare"])

    def test_prepared_receipt_cannot_change_invitation_or_outlive_its_bound_expiry(self) -> None:
        def wrong_invitation(value: CanonicalFamilyRecipient) -> CanonicalFamilyRecipient:
            binding = value.binding.model_copy(update={"invitation_revision": 2})
            return value.model_copy(update={"binding": binding})

        def expired(value: CanonicalFamilyRecipient) -> CanonicalFamilyRecipient:
            return value.model_copy(update={"valid_until": self.clock()})

        def too_long(value: CanonicalFamilyRecipient) -> CanonicalFamilyRecipient:
            return value.model_copy(update={"valid_until": value.binding.expires_at + timedelta(seconds=1)})

        for transform in (wrong_invitation, expired, too_long):
            with self.subTest(transform=transform.__name__):
                self.gateway.prepare_transform = transform
                with self.assertRaises(ProductError) as raised:
                    self.prepare()
                self.assertEqual(raised.exception.status, 403)

    def test_local_identity_is_not_a_real_recipient_and_synthetic_is_explicitly_gated(self) -> None:
        self.gateway.recipient = self.recipient.model_copy(update={"identity_provider": "local_research"})
        with self.assertRaises(ProductError) as raised:
            self.prepare()
        self.assertEqual(raised.exception.status, 403)
        owner = self.owner.model_copy(update={"identity_provider": "local_research", "data_origin": "synthetic"})
        identity = self.inviter.model_copy(update={"identity_provider": "local_research"})
        with self.assertRaises(ProductError) as disabled:
            self.authority.context(identity, owner)
        self.assertEqual(disabled.exception.status, 403)
        configured = replace(self.settings, allow_synthetic_data=True)
        context = self.context.model_copy(
            update={
                "binding": owner,
                "policy": self.context.policy.model_copy(update={"data_origin": "synthetic", "provisional": True}),
            }
        )
        self.gateway.context_reply = context
        authority = FamilyInvitationAuthority(configured, self.clock, transport=self.gateway)
        self.assertEqual(authority.context(identity, owner).binding.data_origin, "synthetic")

    def test_primary_raw_audio_and_wildcard_permissions_are_not_family_role_rules(self) -> None:
        for payload in (
            '{"role":"primary","actions":[],"maximumDurationSeconds":3600}',
            '{"role":"co_guardian","actions":["audio.read"],"maximumDurationSeconds":3600}',
            '{"role":"co_guardian","actions":["*"],"maximumDurationSeconds":3600}',
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    FamilyRoleRule.model_validate_json(payload, strict=True)

    def test_recipient_digests_are_isolated_by_actual_child_and_family(self) -> None:
        original = self.prepare()
        for owner in (
            self.owner.model_copy(update={"child_id": UUID(self.recipient.user_id)}),
            self.owner.model_copy(update={"family_id": UUID(self.recipient.user_id)}),
        ):
            with self.subTest(owner=owner):
                self.gateway.context_reply = self.context.model_copy(update={"binding": owner})
                context = self.authority.context(self.inviter, owner)
                prepared = self.authority.prepare(
                    self.inviter,
                    owner,
                    context,
                    self.assignment,
                    "recipient@controlled.invalid",
                    invitation_id=self.invitation_id,
                    invitation_revision=1,
                )
                self.assertNotEqual(prepared.binding.invitee_identity_hash, original.binding.invitee_identity_hash)
                self.assertNotEqual(prepared.recipient_identity_hash, original.recipient_identity_hash)

    def test_preparation_rechecks_time_after_the_controlled_external_reply(self) -> None:
        def delayed(value: CanonicalFamilyRecipient) -> CanonicalFamilyRecipient:
            self.clock.current = value.valid_until
            return value

        self.gateway.prepare_transform = delayed
        with self.assertRaises(ProductError) as raised:
            self.prepare()
        self.assertEqual(raised.exception.status, 403)

    def test_existing_transport_rejects_non_letter_operations_before_any_external_request(self) -> None:
        transport = GatewayTransport(
            self.settings.guardian_gateway_url, self.settings.guardian_gateway_token, failure=unavailable, denied=denied
        )
        for operation in (
            "families/prepare-target",
            "families/verify_evidence",
            "families/Context",
            "../families/context",
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(ProductError) as raised:
                    transport.post(operation, self.owner, type(self.context))
                self.assertEqual(raised.exception.status, 503)
