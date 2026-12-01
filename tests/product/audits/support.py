from typing import Required, TypedDict
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.product.audits.models import AuditView
from shenban.product.errors import ApiModel
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    InvitationAccepted,
)
from shenban.product.organizations.members.models import MemberView
from shenban.product.organizations.mutations.models import MemberPermissions
from shenban.product.responses import ApiReply

from ..organizations.support import OrganizationInvitationTestCase


class PermissionPatch(TypedDict, total=False):
    expectedRevision: Required[int]
    role: str
    resourceIds: list[str]
    actions: list[str]
    expiresAt: str
    status: str


class ExpectedChange(ApiModel):
    operation_id: str
    membership_id: str
    before: MemberPermissions
    after: MemberPermissions
    policy_version: str | None


class ExpectedDetail(ApiModel):
    event: AuditView
    permission_change: ExpectedChange | None


class AuditDetailCase(OrganizationInvitationTestCase):
    def accepted_member(self) -> MemberView:
        created = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(created.status_code, 201, created.text)
        invitation = ApiReply[CreatedMemberInvitation].model_validate_json(created.content).data
        self.assertIsNotNone(invitation.acceptance_path)
        self.invitation_token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        evidence = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation.invitation_id, clock=lambda: self.now
        )
        self.proof_ref = evidence.identity_proof_ref
        acceptance = AcceptInvitation(token=self.invitation_token, identity_proof_ref=self.proof_ref)
        accepted = self.receiver.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json=acceptance.model_dump(mode="json", by_alias=True),
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        membership_id = ApiReply[InvitationAccepted].model_validate_json(accepted.content).data.membership_id
        response = self.sender.get(f"/api/v1/ops/members/{membership_id}", headers={"X-Organization-ID": self.org_id})
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[MemberView].model_validate_json(response.content).data

    def change_member(
        self, member: MemberView, body: PermissionPatch, *, client: TestClient | None = None, csrf: str | None = None
    ) -> ApiReply[MemberView]:
        response = (client or self.sender).patch(
            f"/api/v1/ops/members/{member.membership_id}",
            json=body,
            headers={**self.headers, "X-CSRF-Token": csrf or self.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[MemberView].model_validate_json(response.content)

    def member_event(self, member: MemberView) -> AuditView:
        response = self.sender.get(
            "/api/v1/audit-events",
            params={"resourceId": member.membership_id},
            headers={"X-Organization-ID": self.org_id},
        )
        self.assertEqual(response.status_code, 200, response.text)
        events = ApiReply[tuple[AuditView, ...]].model_validate_json(response.content).data
        return next(
            event for event in events if event.action == "membership.updated" and event.diff.revision == member.revision
        )

    def read_detail(self, audit_id: str, *, client: TestClient | None = None) -> ApiReply[ExpectedDetail]:
        response = (client or self.sender).get(
            f"/api/v1/audit-events/{audit_id}", headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        return ApiReply[ExpectedDetail].model_validate_json(response.content)
