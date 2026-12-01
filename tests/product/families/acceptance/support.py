from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx import Response

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.database import ProductSettings, connect
from shenban.product.families.invitation_acceptance.models import FamilyInvitationAccepted
from shenban.product.families.invitations.models import (
    FamilyAcceptanceQuery,
    FamilyAcceptanceVerification,
    FamilyInvitationBinding,
    FamilyInvitationContext,
    FamilyInvitationPolicy,
    FamilyOwnerBinding,
    FamilyPrepareQuery,
    FamilyRoleRule,
)
from shenban.product.families.invitations.resources import CreatedFamilyInvitation
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, Role
from shenban.product.organizations.invitations.models import AcceptInvitation
from shenban.product.responses import ApiReply
from tests.product.families.creation_support import (
    ControlledFamilyNetwork,
    ControlledFamilyResponse,
    FamilyCreationCase,
)
from tests.product.support import NoSpeech


@dataclass(frozen=True)
class ControlledFamilyProof:
    invitation: FamilyInvitationBinding
    recipient_id: str
    valid_until: datetime


@dataclass(frozen=True)
class AcceptanceCounts:
    acceptances: int
    permissions: int
    operations: int
    relationships: int
    guardian_roles: int
    audits: int
    outbox: int
    grants: int
    consents: int


class AcceptanceNetwork(ControlledFamilyNetwork):
    def __init__(self, clock: Callable[[], datetime]) -> None:
        super().__init__(clock())
        self.clock = clock
        self.actions = ("child.read", "progress.read")
        self.preparations: dict[str, FamilyPrepareQuery] = {}
        self.proofs: dict[str, ControlledFamilyProof] = {}
        self.after_verify: Callable[[FamilyAcceptanceQuery], None] | None = None
        self.verification_transform: Callable[[FamilyAcceptanceVerification], FamilyAcceptanceVerification] | None = (
            None
        )

    def open(self, request: Request, timeout: float) -> ControlledFamilyResponse:
        operation = urlsplit(request.full_url).path.removeprefix("/guardian/")
        assert isinstance(request.data, bytes)
        if operation == "families/context":
            assert request.get_header("Authorization") == "Bearer controlled-family-token"
            self.calls.append(operation)
            owner = FamilyOwnerBinding.model_validate_json(request.data, strict=True)
            context = FamilyInvitationContext(
                binding=owner,
                policy=FamilyInvitationPolicy(
                    available=True,
                    data_origin=owner.data_origin,
                    policy_version=f"controlled-synthetic-family-{self.policy_suffix}",
                    provisional=True,
                    valid_until=self.now + timedelta(days=2),
                    rules=(FamilyRoleRule(role="co_guardian", actions=self.actions, maximum_duration_seconds=86400),),
                ),
                assignable_actions=("child.read", "progress.read", "plan.read"),
            )
            return ControlledFamilyResponse(context.model_dump_json(by_alias=True).encode(), self.context_status)
        if operation == "families/prepare":
            preparation = FamilyPrepareQuery.model_validate_json(request.data, strict=True)
            self.preparations[str(preparation.binding.invitation_id)] = preparation
            return super().open(request, timeout)
        if operation != "families/verify":
            raise AssertionError("未约定的受控家庭接受网关操作")
        self.calls.append(operation)
        query = FamilyAcceptanceQuery.model_validate_json(request.data, strict=True)
        proof = self.proofs.get(query.identity_proof_ref)
        if (
            proof is None
            or proof.invitation != query.binding.invitation
            or proof.recipient_id != str(query.binding.acceptor_id)
            or query.binding.identity_provider != "local_research"
            or query.binding.identity_subject != proof.recipient_id
        ):
            return ControlledFamilyResponse(b"{}", 403)
        reply = FamilyAcceptanceVerification(
            binding=query.binding,
            identity_proof_ref=query.identity_proof_ref,
            data_origin=query.binding.invitation.owner.data_origin,
            identity_matched=True,
            relationship_verified=True,
            verification_ref="controlled-family-relationship-verification",
            verified_at=self.clock(),
            valid_until=proof.valid_until,
            provisional=True,
            approval_ref=None,
            approved_at=None,
        )
        if self.verification_transform:
            reply = self.verification_transform(reply)
        if self.after_verify:
            self.after_verify(query)
        return ControlledFamilyResponse(reply.model_dump_json(by_alias=True).encode())


class AcceptanceCase(FamilyCreationCase):
    def setUp(self) -> None:
        super().setUp()
        self.acceptance_network = AcceptanceNetwork(self.clock)
        self.network = self.acceptance_network
        network_patch = patch("shenban.product.gateway.build_opener", return_value=self.acceptance_network)
        network_patch.start()
        self.addCleanup(network_patch.stop)
        self.receiver = provision_identity(self.settings, "接受受控收件人", (Role.COLLABORATOR,), clock=self.clock)
        self.recipient: TestClient = self.client()
        self.recipient.__enter__()
        self.addCleanup(self.recipient.__exit__, None, None, None)
        login = self.recipient.post(
            "/api/v1/session/login",
            json=LoginRequest(credential=self.receiver.credential).model_dump(mode="json", by_alias=True),
        )
        self.assertEqual(login.status_code, 200, login.text)
        self.recipient_session = IdentityResponse.model_validate_json(login.content)

    def invited(self) -> CreatedFamilyInvitation:
        return self.create_invitation(self.body()).data

    def acceptance_body(self, invitation: CreatedFamilyInvitation) -> AcceptInvitation:
        fragment = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)
        token = fragment["token"][0]
        reference = str(uuid4())
        prepared = self.acceptance_network.preparations[invitation.invitation_id]
        self.acceptance_network.proofs[reference] = ControlledFamilyProof(
            prepared.binding, self.receiver.user_id, self.now + timedelta(minutes=5)
        )
        return AcceptInvitation(token=token, identity_proof_ref=reference)

    def headers(self, key: str | None = None) -> dict[str, str]:
        return {"X-CSRF-Token": self.recipient_session.meta.csrf_token, "Idempotency-Key": key or str(uuid4())}

    def accept_path(self, invitation_id: str) -> str:
        return f"/api/v1/invitations/{invitation_id}/accept"

    def submit(self, invitation_id: str, body: AcceptInvitation, key: str | None = None) -> Response:
        response: Response = self.recipient.post(
            self.accept_path(invitation_id), json=body.model_dump(mode="json", by_alias=True), headers=self.headers(key)
        )
        return response

    def accepted(
        self, invitation_id: str, body: AcceptInvitation, key: str | None = None
    ) -> ApiReply[FamilyInvitationAccepted]:
        response = self.submit(invitation_id, body, key)
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_public(response.text)
        return ApiReply[FamilyInvitationAccepted].model_validate_json(response.content)

    def acceptance_counts(self) -> AcceptanceCounts:
        with connect(self.settings) as connection:
            tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

            def count(table: str) -> int:
                return int(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]) if table in tables else 0

            return AcceptanceCounts(
                count("product_family_invitation_acceptances"),
                count("product_family_relationship_permissions"),
                count("product_family_acceptance_operations"),
                count("guardian_children"),
                int(
                    connection.execute(
                        "SELECT count(*) FROM identity_roles WHERE user_id = ? AND role = 'guardian'",
                        (self.receiver.user_id,),
                    ).fetchone()[0]
                ),
                int(
                    connection.execute(
                        "SELECT count(*) FROM product_audit_events WHERE action IN "
                        "('family_invitation.accepted', 'guardian_relationship.verified')"
                    ).fetchone()[0]
                ),
                int(
                    connection.execute(
                        "SELECT count(*) FROM product_outbox WHERE event_type IN "
                        "('family_invitation.accepted', 'guardian_relationship.verified')"
                    ).fetchone()[0]
                ),
                count("product_grants"),
                count("product_consents"),
            )

    def history_path(self, invitation_id: str, operation_id: str) -> str:
        return f"/api/v1/invitation-acceptance-operations/{operation_id}?invitationId={invitation_id}"

    def client_for_settings(self, settings: ProductSettings) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "audio"), product_settings=settings, product_clock=self.clock
            ),
            base_url="https://testserver",
        )
