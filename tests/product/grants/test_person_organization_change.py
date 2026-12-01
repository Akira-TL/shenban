from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from shenban.product.children.models import ConsentView
from shenban.product.grants.models import GrantContext, GrantOperation, GrantView, SaveGrant
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.fixtures.models import SyntheticMemberPolicyRequest
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    CreateMemberInvitation,
    InvitationAccepted,
)
from shenban.product.responses import ApiReply

from ..organizations.support import OrganizationInvitationTestCase


class PersonOrganizationChangeTests(OrganizationInvitationTestCase):
    def join(self, org_id: str) -> str:
        body = CreateMemberInvitation(
            invitee_contact=f"local_research:{self.recipient.user_id}",
            name="同一协同对象",
            role="admin",
            resource_ids=(UUID(org_id),),
            actions=("members.read", "members.invite", "members.update", "audit.read"),
            expires_at=self.now + timedelta(hours=1),
        )
        created = self.sender.post(
            "/api/v1/ops/members",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-Organization-ID": org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(created.status_code, 201, created.text)
        invitation = ApiReply[CreatedMemberInvitation].model_validate_json(created.content).data
        token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation.invitation_id, clock=lambda: self.now
        )
        accepted = self.receiver.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json=AcceptInvitation(token=token, identity_proof_ref=proof.identity_proof_ref).model_dump(
                mode="json", by_alias=True
            ),
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        membership_id = ApiReply[InvitationAccepted].model_validate_json(accepted.content).data.membership_id
        install_synthetic_member_policy(
            self.settings,
            SyntheticMemberPolicyRequest(
                actor_id=UUID(self.recipient.user_id),
                org_id=UUID(org_id),
                operation_id=uuid4(),
                expected_revision=0,
                enabled=True,
                therapist_actions=("report.read",),
            ),
            clock=lambda: self.now,
        )
        changed = self.sender.patch(
            f"/api/v1/ops/members/{membership_id}",
            json={"expectedRevision": 1, "role": "therapist", "actions": ["report.read"]},
            headers={"X-Organization-ID": org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        return membership_id

    def test_explicit_new_organization_context_keeps_old_fact_until_a_separate_save_and_confirmation(self) -> None:
        owner = self.registered_child()
        new_org = bootstrap_synthetic_organization(
            self.settings,
            "新协同机构",
            self.administrator.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        ).organization.org_id
        self.join(self.org_id)
        new_membership = self.join(new_org)
        listed = owner.client.get(f"/api/v1/children/{owner.child.child_id}/consents")
        self.assertEqual(listed.status_code, 200, listed.text)
        consents = ApiReply[tuple[ConsentView, ...]].model_validate_json(listed.content).data
        service = next(item for item in consents if item.purpose == "service")
        body = SaveGrant(
            subject_type="person",
            scopes=("report.read",),
            purposes=("service",),
            consent_id=UUID(service.consent_id),
            expires_at=self.now + timedelta(minutes=30),
            status="configured",
            expected_revision=0,
            org_id=UUID(self.org_id),
        )
        path = f"/api/v1/children/{owner.child.child_id}/grants/{self.recipient.user_id}"
        previous = body
        original_operation = ""
        first_grant: GrantView | None = None
        for revision, org_id, status in (
            (0, self.org_id, "configured"),
            (1, self.org_id, "active"),
            (2, new_org, "configured"),
            (3, new_org, "active"),
        ):
            if revision == 2:
                context_response = owner.client.get(
                    f"/api/v1/children/{owner.child.child_id}/grant-context",
                    params={"subjectType": "person", "subjectId": self.recipient.user_id, "orgId": new_org},
                )
                self.assertEqual(context_response.status_code, 200, context_response.text)
                context = ApiReply[GrantContext].model_validate_json(context_response.content).data
                self.assertEqual(context.policy.subject.org_id, new_org)
                self.assertEqual(context.policy.subject.membership_id, new_membership)
                self.assertIsNotNone(context.current_grant)
                if context.current_grant is not None:
                    self.assertEqual(context.current_grant.org_id, self.org_id)
                    self.assertEqual(context.current_grant.effective_status, "active")
            key = str(uuid4())
            previous = previous.model_copy(
                update={"org_id": UUID(org_id), "status": status, "expected_revision": revision}
            )
            saved = owner.client.put(
                path, json=previous.model_dump(mode="json", by_alias=True), headers=owner.headers(key)
            )
            self.assertEqual(saved.status_code, 200, saved.text)
            value = ApiReply[GrantView].model_validate_json(saved.content).data
            self.assertEqual(value.org_id, org_id)
            self.assertEqual(value.revision, revision + 1)
            if first_grant is None:
                first_grant = value
            self.assertEqual(value.grant_id, first_grant.grant_id)
            if revision == 1:
                original_operation = key
            if revision == 2:
                self.assertEqual(value.status, "configured")
                self.assertIsNone(value.authorization)
                self.assertEqual(value.effective_scopes, ())
                self.assertTrue(value.needs_confirmation)
            if revision == 3:
                self.assertEqual(value.status, "active")
                self.assertIsNotNone(value.authorization)
                if value.authorization is not None:
                    self.assertEqual(value.authorization.org_id, new_org)
        historical = owner.client.get(
            f"/api/v1/children/{owner.child.child_id}/grant-operations/{original_operation}",
            params={"subjectType": "person", "subjectId": self.recipient.user_id},
        )
        self.assertEqual(historical.status_code, 200, historical.text)
        original = ApiReply[GrantOperation].model_validate_json(historical.content).data.result
        self.assertEqual(original.org_id, self.org_id)
        current = owner.client.get(path, params={"subjectType": "person"})
        self.assertEqual(current.status_code, 200, current.text)
        self.assertEqual(ApiReply[GrantView].model_validate_json(current.content).data.org_id, new_org)
