from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.organizations.invitations.models import CreatedMemberInvitation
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
