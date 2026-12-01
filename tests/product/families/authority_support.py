import unittest
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.errors import ApiModel
from shenban.product.families.invitations.models import (
    CanonicalFamilyRecipient,
    FamilyAcceptanceQuery,
    FamilyAcceptanceVerification,
    FamilyInvitationAssignment,
    FamilyInvitationContext,
    FamilyInvitationPolicy,
    FamilyOwnerBinding,
    FamilyPrepareQuery,
    FamilyRoleRule,
    PreparedFamilyInvitee,
)
from shenban.product.families.invitations.policy import FamilyInvitationAuthority, denied, unavailable
from shenban.product.gateway import GatewayTransport
from shenban.product.identity.models import IdentityView, Role


@dataclass
class ControlledClock:
    current: datetime

    def __call__(self) -> datetime:
        return self.current


class ControlledGateway(GatewayTransport):
    def __init__(self, clock: ControlledClock, context: FamilyInvitationContext, recipient: IdentityView) -> None:
        super().__init__("https://controlled.invalid", "controlled-token", failure=unavailable, denied=denied)
        self.clock, self.context_reply, self.recipient = clock, context, recipient
        self.calls: list[str] = []
        self.last_prepare: FamilyPrepareQuery | None = None
        self.last_verify: FamilyAcceptanceQuery | None = None
        self.prepare_transform: Callable[[CanonicalFamilyRecipient], CanonicalFamilyRecipient] | None = None
        self.verify_transform: Callable[[FamilyAcceptanceVerification], FamilyAcceptanceVerification] | None = None

    def post[Model: ApiModel](
        self, operation: str, query: ApiModel, model: type[Model], *, verify: bool = False
    ) -> Model:
        self.calls.append(operation)
        response: ApiModel
        if operation == "families/context":
            response = self.context_reply
        elif operation == "families/prepare":
            assert isinstance(query, FamilyPrepareQuery)
            assert verify
            self.last_prepare = query
            prepared = CanonicalFamilyRecipient(
                binding=query.binding,
                request_digest=query.request_digest,
                recipient_ref="controlled-recipient-reference",
                identity_provider=self.recipient.identity_provider,
                identity_subject=self.recipient.identity_subject,
                prepared_at=self.clock(),
                valid_until=min(query.binding.expires_at, self.clock() + timedelta(minutes=20)),
            )
            response = self.prepare_transform(prepared) if self.prepare_transform else prepared
        elif operation == "families/verify":
            assert isinstance(query, FamilyAcceptanceQuery)
            assert verify
            self.last_verify = query
            evidence = FamilyAcceptanceVerification(
                binding=query.binding,
                identity_proof_ref=query.identity_proof_ref,
                data_origin=query.binding.invitation.owner.data_origin,
                identity_matched=True,
                relationship_verified=True,
                verification_ref="controlled-verification-reference",
                verified_at=self.clock(),
                valid_until=self.clock() + timedelta(minutes=5),
                provisional=False,
                approval_ref="controlled-evidence-approval",
                approved_at=self.clock() - timedelta(seconds=1),
            )
            response = self.verify_transform(evidence) if self.verify_transform else evidence
        else:
            raise AssertionError("未约定的受控网关操作")
        try:
            return model.model_validate_json(response.model_dump_json(by_alias=True), strict=True)
        except ValueError:
            raise unavailable() from None


class AuthorityCase(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = ControlledClock(datetime(2030, 1, 1, tzinfo=UTC))
        self.settings = ProductSettings(
            database_path=Path("unused-family-authority.sqlite3"),
            guardian_gateway_url="https://controlled.invalid/guardian",
            guardian_gateway_token="controlled-token",
            invitation_signing_key="01" * 32,
        )
        self.inviter = IdentityView(
            user_id="11111111-1111-4111-8111-111111111111",
            identity_provider="controlled-guardian",
            identity_subject="controlled-inviter",
            display_name="受控边界发起者",
            verified_at=self.clock() - timedelta(days=1),
            roles=(Role.GUARDIAN,),
        )
        self.recipient = IdentityView(
            user_id="66666666-6666-4666-8666-666666666666",
            identity_provider="controlled-guardian",
            identity_subject="controlled-receiver-subject",
            display_name="受控边界接收者",
            verified_at=self.clock() - timedelta(days=1),
            roles=(Role.GUARDIAN,),
        )
        self.owner = FamilyOwnerBinding(
            inviter_id=UUID(self.inviter.user_id),
            identity_provider=self.inviter.identity_provider,
            identity_subject=self.inviter.identity_subject,
            child_id=UUID("22222222-2222-4222-8222-222222222222"),
            family_id=UUID("33333333-3333-4333-8333-333333333333"),
            relationship_id=UUID("44444444-4444-4444-8444-444444444444"),
            relationship_revision=3,
            relationship_role="primary",
            relationship_verified=True,
            data_origin="real",
        )
        self.invitation_id = UUID("55555555-5555-4555-8555-555555555555")
        self.context = FamilyInvitationContext(
            binding=self.owner,
            policy=FamilyInvitationPolicy(
                available=True,
                data_origin="real",
                policy_version="controlled-family-policy-v1",
                provisional=False,
                approval_ref="controlled-policy-approval",
                approved_at=self.clock() - timedelta(days=1),
                valid_until=self.clock() + timedelta(hours=2),
                rules=(FamilyRoleRule(role="co_guardian", actions=("progress.read",), maximum_duration_seconds=3600),),
            ),
            assignable_actions=("progress.read",),
        )
        self.assignment = FamilyInvitationAssignment(
            role="co_guardian", expires_at=self.clock() + timedelta(minutes=30)
        )
        self.gateway = ControlledGateway(self.clock, self.context, self.recipient)
        self.authority = FamilyInvitationAuthority(self.settings, self.clock, transport=self.gateway)

    def prepare(self) -> PreparedFamilyInvitee:
        context = self.authority.context(self.inviter, self.owner)
        return self.authority.prepare(
            self.inviter,
            self.owner,
            context,
            self.assignment,
            "recipient@controlled.invalid",
            invitation_id=self.invitation_id,
            invitation_revision=1,
        )
