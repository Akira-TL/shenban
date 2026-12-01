from datetime import timedelta
from typing import Required, TypedDict
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from shenban.product.children.models import ConsentView
from shenban.product.grants.models import GrantView, SaveGrant
from shenban.product.organizations.fixtures.models import SyntheticMemberPolicyRequest
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    InvitationAccepted,
)
from shenban.product.organizations.members.models import MemberView
from shenban.product.responses import ApiReply

from ..organizations.support import OrganizationInvitationTestCase


class MemberChange(TypedDict, total=False):
    expectedRevision: Required[int]
    role: str
    actions: list[str]
    resourceIds: list[str]


class MemberGrantProjectionTests(OrganizationInvitationTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.registered_child()
        response = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(response.status_code, 201)
        invitation = ApiReply[CreatedMemberInvitation].model_validate_json(response.content).data
        token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation.invitation_id, clock=lambda: self.now
        )
        response = self.receiver.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json=AcceptInvitation(token=token, identity_proof_ref=proof.identity_proof_ref).model_dump(
                mode="json", by_alias=True
            ),
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 200)
        self.membership_id = ApiReply[InvitationAccepted].model_validate_json(response.content).data.membership_id
        install_synthetic_member_policy(
            self.settings,
            SyntheticMemberPolicyRequest(
                actor_id=UUID(self.recipient.user_id),
                org_id=UUID(self.org_id),
                operation_id=uuid4(),
                expected_revision=0,
                enabled=True,
                therapist_actions=("report.read", "audio.read"),
            ),
            clock=lambda: self.now,
        )
        self.change_member(MemberChange(expectedRevision=1, role="therapist", actions=["audio.read", "report.read"]))
        consents = self.owner.client.get(f"/api/v1/children/{self.owner.child.child_id}/consents")
        self.assertEqual(consents.status_code, 200)
        values = ApiReply[tuple[ConsentView, ...]].model_validate_json(consents.content).data
        service = next(item for item in values if item.purpose == "service")
        self.grant_path = f"/api/v1/children/{self.owner.child.child_id}/grants/{self.recipient.user_id}"
        configuration = SaveGrant(
            subject_type="person",
            scopes=("audio.read",),
            purposes=("service",),
            consent_id=UUID(service.consent_id),
            expires_at=self.now + timedelta(minutes=30),
            status="configured",
            expected_revision=0,
            org_id=UUID(self.org_id),
        )
        for body in (configuration, configuration.model_copy(update={"status": "active", "expected_revision": 1})):
            response = self.owner.client.put(
                self.grant_path, json=body.model_dump(mode="json", by_alias=True), headers=self.owner.headers()
            )
            self.assertEqual(response.status_code, 200)

    def change_member(self, body: MemberChange) -> MemberView:
        response = self.sender.patch(
            f"/api/v1/ops/members/{self.membership_id}",
            json=body,
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 200)
        return ApiReply[MemberView].model_validate_json(response.content).data

    def current(self) -> GrantView:
        response = self.owner.client.get(self.grant_path, params={"subjectType": "person"})
        self.assertEqual(response.status_code, 200)
        return ApiReply[GrantView].model_validate_json(response.content).data

    def test_person_projection_respects_current_assigned_actions_and_resources(self) -> None:
        initial = self.current()
        self.assertEqual(
            (initial.status, initial.effective_status, initial.effective_scopes), ("active", "active", ("audio.read",))
        )
        self.change_member(MemberChange(expectedRevision=2, actions=["report.read"]))
        denied = self.current()
        self.assertEqual((denied.status, denied.effective_status, denied.effective_scopes), ("active", "blocked", ()))
        self.assertIsNotNone(denied.authorization)
        self.assertEqual(denied.effective_purposes, ())
        self.assertEqual(denied.subject.membership_revision, 3)
        self.change_member(MemberChange(expectedRevision=3, actions=["audio.read", "report.read"], resourceIds=[]))
        without_resources = self.current()
        self.assertEqual((without_resources.effective_status, without_resources.effective_scopes), ("blocked", ()))
