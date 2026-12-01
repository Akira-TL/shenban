from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    InvitationAccepted,
    MemberInvitation,
    RevokeInvitation,
)
from shenban.product.responses import ApiReply

from ..support import NoSpeech
from .support import OrganizationInvitationTestCase


class InvitationResponseTimeTests(OrganizationInvitationTestCase):
    def advancing_clock(self) -> datetime:
        self.now += timedelta(milliseconds=1)
        return self.now

    def client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "audio"),
                product_settings=self.settings,
                product_clock=self.advancing_clock,
            ),
            base_url="https://testserver",
        )

    def create_invitation(self) -> ApiReply[CreatedMemberInvitation]:
        response = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(response.status_code, 201)
        reply = ApiReply[CreatedMemberInvitation].model_validate(response.json())
        self.assertEqual(response.headers["X-Request-ID"], reply.meta.request_id)
        self.assertEqual(reply.meta.operation_id, self.key)
        self.assertEqual(reply.meta.revision, reply.data.revision)
        return reply

    def test_creation_response_time_is_not_before_saved_invitation(self) -> None:
        reply = self.create_invitation()
        self.assertLessEqual(reply.data.updated_at, reply.meta.server_time)

    def test_acceptance_response_time_is_not_before_accepted_membership(self) -> None:
        invitation = self.create_invitation().data
        assert invitation.acceptance_path is not None
        token = parse_qs(urlsplit(invitation.acceptance_path).fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation.invitation_id, clock=self.advancing_clock
        )
        body = AcceptInvitation(token=token, identity_proof_ref=proof.identity_proof_ref)
        key = str(uuid4())
        response = self.receiver.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": key},
        )
        self.assertEqual(response.status_code, 200)
        reply = ApiReply[InvitationAccepted].model_validate(response.json())
        self.assertEqual(response.headers["X-Request-ID"], reply.meta.request_id)
        self.assertEqual(reply.meta.operation_id, key)
        self.assertEqual(reply.data.operation_id, key)
        self.assertEqual(reply.meta.revision, reply.data.invitation_revision)
        self.assertLessEqual(reply.data.accepted_at, reply.meta.server_time)

    def test_revocation_response_time_is_not_before_saved_revocation(self) -> None:
        invitation = self.create_invitation().data
        key = str(uuid4())
        body = RevokeInvitation(reason="响应时间回归验证", expected_revision=invitation.revision)
        response = self.sender.post(
            f"/api/v1/ops/member-invitations/{invitation.invitation_id}/revoke",
            json=body.model_dump(mode="json", by_alias=True),
            headers={**self.headers, "Idempotency-Key": key},
        )
        self.assertEqual(response.status_code, 200)
        reply = ApiReply[MemberInvitation].model_validate(response.json())
        self.assertEqual(response.headers["X-Request-ID"], reply.meta.request_id)
        self.assertEqual(reply.meta.operation_id, key)
        self.assertEqual(reply.meta.revision, reply.data.revision)
        self.assertEqual(reply.data.status, "revoked")
        self.assertGreater(reply.data.updated_at, invitation.updated_at)
        self.assertLessEqual(reply.data.updated_at, reply.meta.server_time)
