from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from email.message import EmailMessage
from io import BytesIO
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import Request
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.children.models import (
    ChildProfile,
    ChildView,
    CreateChildRequest,
    PrepareConsentRequest,
    PreparedConsentView,
)
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.database import connect
from shenban.product.errors import ApiModel
from shenban.product.families.invitations.models import (
    CanonicalFamilyRecipient,
    FamilyInvitationContext,
    FamilyInvitationPolicy,
    FamilyOwnerBinding,
    FamilyPrepareQuery,
    FamilyRoleRule,
)
from shenban.product.families.invitations.resources import (
    CreatedFamilyInvitation,
    CreateFamilyInvitation,
    FamilyInvitationContextView,
)
from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.responses import ApiReply
from tests.product.support import NoSpeech, ProductTestCase


class ControlledFamilyResponse(BytesIO):
    def __init__(self, body: bytes, status: int = 200) -> None:
        super().__init__(body)
        self.status = status
        self.headers = EmailMessage()
        self.headers["Content-Type"] = "application/json"
        self.headers["Content-Length"] = str(len(body))

    def isclosed(self) -> bool:
        return self.closed or self.tell() >= len(self.getvalue())


class ControlledFamilyNetwork:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.calls: list[str] = []
        self.context_status = 200
        self.policy_suffix = "v1"
        self.actions: tuple[str, ...] = ("progress.read",)
        self.after_prepare: Callable[[FamilyPrepareQuery], None] | None = None

    def open(self, request: Request, timeout: float) -> ControlledFamilyResponse:
        url = urlsplit(request.full_url)
        assert url.scheme == "https" and url.hostname == "controlled.invalid"
        assert request.get_header("Authorization") == "Bearer controlled-family-token"
        assert timeout == 10
        assert isinstance(request.data, bytes)
        operation = url.path.removeprefix("/guardian/")
        self.calls.append(operation)
        reply: ApiModel
        if operation == "families/context":
            owner = FamilyOwnerBinding.model_validate_json(request.data, strict=True)
            reply = FamilyInvitationContext(
                binding=owner,
                policy=FamilyInvitationPolicy(
                    available=True,
                    data_origin=owner.data_origin,
                    policy_version=f"controlled-synthetic-family-{self.policy_suffix}",
                    provisional=True,
                    valid_until=self.now + timedelta(days=2),
                    rules=(FamilyRoleRule(role="co_guardian", actions=self.actions, maximum_duration_seconds=86400),),
                ),
                assignable_actions=("progress.read", "plan.read"),
            )
            return ControlledFamilyResponse(reply.model_dump_json(by_alias=True).encode(), self.context_status)
        if operation != "families/prepare":
            raise AssertionError("创建不应发起家庭接受验证或外部发送操作")
        query = FamilyPrepareQuery.model_validate_json(request.data, strict=True)
        assert query.invitee_contact.startswith("local_research:")
        receiver = str(UUID(query.invitee_contact.removeprefix("local_research:")))
        reply = CanonicalFamilyRecipient(
            binding=query.binding,
            request_digest=query.request_digest,
            recipient_ref=f"controlled-local-recipient:{receiver}",
            identity_provider="local_research",
            identity_subject=receiver,
            prepared_at=self.now,
            valid_until=query.binding.expires_at,
        )
        if self.after_prepare:
            self.after_prepare(query)
        return ControlledFamilyResponse(reply.model_dump_json(by_alias=True).encode())


@dataclass(frozen=True)
class CreationCounts:
    invitations: int
    policies: int
    operations: int
    audit: int
    outbox: int
    relationships: int
    grants: int


class FamilyCreationCase(ProductTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.advancing = False
        self.settings = replace(
            self.settings,
            guardian_gateway_url="https://controlled.invalid/guardian",
            guardian_gateway_token="controlled-family-token",
            invitation_signing_key="02" * 32,
        )
        self.network = ControlledFamilyNetwork(self.now)
        self.gateway_patch = patch("shenban.product.gateway.build_opener", return_value=self.network)
        self.gateway_patch.start()
        self.addCleanup(self.gateway_patch.stop)
        self.owner = self.registered_child()
        self.family = self.owner.client
        self.receiver = provision_identity(
            self.settings, "家庭创建受控收件人", (Role.GUARDIAN,), clock=lambda: self.now
        )

    def clock(self) -> datetime:
        value = self.now
        if self.advancing:
            self.now += timedelta(milliseconds=1)
        return value

    def client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "audio"), product_settings=self.settings, product_clock=self.clock
            ),
            base_url="https://testserver",
        )

    def body(self, *, name: str = "受控家庭成员", receiver_id: str | None = None) -> CreateFamilyInvitation:
        response = self.family.get(self.path("family-invitation-context"))
        self.assertEqual(response.status_code, 200, response.text)
        context = ApiReply[FamilyInvitationContextView].model_validate_json(response.content).data
        self.assertTrue(context.available)
        if context.policy_version is None or context.policy_digest is None:
            raise AssertionError("创建前必须读取确切政策版本及完整摘要")
        return CreateFamilyInvitation(
            child_id=UUID(self.owner.child.child_id),
            invitee_contact=f"local_research:{receiver_id or self.receiver.user_id}",
            name=name,
            role="co_guardian",
            expires_at=self.now + timedelta(hours=1),
            policy_version=context.policy_version,
            policy_digest=context.policy_digest,
        )

    def path(self, suffix: str) -> str:
        return f"/api/v1/children/{self.owner.child.child_id}/{suffix}"

    def create_invitation(
        self, body: CreateFamilyInvitation, key: str | None = None
    ) -> ApiReply[CreatedFamilyInvitation]:
        response = self.family.post(
            "/api/v1/family-invitations",
            json=body.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(key),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return ApiReply[CreatedFamilyInvitation].model_validate_json(response.content)

    def assert_public(self, text: str) -> None:
        for field in (
            "identitySubject",
            "inviteeContact",
            "recipientRef",
            "prepared",
            "preparedJson",
            "tokenDigest",
            "receiptDigest",
            "requestDigest",
            "verificationRef",
            "identityProofRef",
            "approvalRef",
        ):
            self.assertNotIn(f'"{field}"', text)

    def counts(self) -> CreationCounts:
        with connect(self.settings) as connection:

            def count(table: str) -> int:
                return int(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0])

            audit = int(
                connection.execute(
                    "SELECT count(*) FROM product_audit_events WHERE resource_type = 'family_invitation'"
                ).fetchone()[0]
            )
            outbox = int(
                connection.execute(
                    "SELECT count(*) FROM product_outbox WHERE event_type LIKE 'family_invitation.%'"
                ).fetchone()[0]
            )
            return CreationCounts(
                count("product_family_invitations"),
                count("product_family_invitation_policies"),
                count("product_family_invitation_operations"),
                audit,
                outbox,
                count("guardian_children"),
                count("product_grants"),
            )

    def another_child(self) -> ChildView:
        profile = ChildProfile(nickname="第二位受控儿童", age_years=6)
        permit = issue_synthetic_permission(self.settings, self.owner.actor_id, profile, clock=self.clock)
        key = str(uuid4())
        preparation = PrepareConsentRequest(
            operation_id=UUID(key),
            profile=profile,
            verification_ref=permit.verification_ref,
            policy_version=permit.policy_version,
            service=True,
        )
        response = self.family.post(
            "/api/v1/onboarding/consents",
            json=preparation.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(key),
        )
        self.assertEqual(response.status_code, 201, response.text)
        prepared = ApiReply[PreparedConsentView].model_validate_json(response.content)
        body = CreateChildRequest(
            nickname=profile.nickname,
            age_years=profile.age_years,
            verification_ref=permit.verification_ref,
            consent_id=prepared.data.consent_id,
        )
        response = self.family.post(
            "/api/v1/children", json=body.model_dump(mode="json", by_alias=True), headers=self.owner.headers(key)
        )
        self.assertEqual(response.status_code, 201, response.text)
        return ApiReply[ChildView].model_validate_json(response.content).data
