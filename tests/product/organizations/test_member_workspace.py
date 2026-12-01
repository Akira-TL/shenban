from dataclasses import replace
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence

from .support import OrganizationInvitationTestCase


class MemberWorkspaceTests(OrganizationInvitationTestCase):
    def test_organization_choices_are_paged_scoped_and_hide_disabled_test_data(self) -> None:
        identifiers = {self.org_id}
        for index in range(20):
            item = bootstrap_synthetic_organization(
                self.settings,
                f"机构选择{index}",
                self.administrator.user_id,
                self.seeded.membership.expires_at,
                uuid4(),
                clock=lambda: self.now,
            )
            identifiers.add(item.organization.org_id)
        first = self.sender.get("/api/v1/ops/member-organizations")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(first.json()["data"]), 20)
        cursor = first.json()["meta"]["nextCursor"]
        self.assertTrue(first.json()["meta"]["hasMore"])
        second = self.sender.get("/api/v1/ops/member-organizations", params={"cursor": cursor})
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(second.json()["data"]), 1)
        actual = [item["orgId"] for item in first.json()["data"] + second.json()["data"]]
        self.assertEqual(actual, sorted(identifiers, reverse=True))
        self.assertEqual(
            self.receiver.get("/api/v1/ops/member-organizations", params={"cursor": cursor}).status_code, 422
        )
        self.assertEqual(self.receiver.get("/api/v1/ops/member-organizations").json()["data"], [])
        self.settings = replace(self.settings, allow_synthetic_data=False)
        with self.client() as production:
            production.cookies.update(self.sender.cookies)
            self.assertEqual(production.get("/api/v1/ops/member-organizations").json()["data"], [])

    def test_summary_rejects_unowned_scope_and_keeps_expiry_separate_from_zero(self) -> None:
        headers = {"X-Organization-ID": self.org_id}
        self.assertEqual(self.receiver.get("/api/v1/ops/members/summary", headers=headers).status_code, 403)
        self.assertEqual(
            self.sender.get("/api/v1/ops/members/summary", headers={"X-Organization-ID": str(uuid4())}).status_code, 404
        )
        summary = self.sender.get("/api/v1/ops/members/summary", headers=headers)
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.json()["data"]["totalMemberCount"], 1)
        roles = summary.json()["data"]["roleCounts"]
        self.assertEqual(len(roles), 9)
        self.assertEqual(sum(row["count"] for row in roles), 1)

    def test_names_and_summary_follow_real_invitation_and_acceptance(self) -> None:
        choices = self.sender.get("/api/v1/ops/member-organizations")
        self.assertEqual(choices.status_code, 200)
        self.assertEqual(len(choices.json()["data"]), 1)
        self.assertEqual(choices.json()["data"][0]["name"], "邀请事务测试")
        self.assertEqual(choices.json()["data"][0]["orgId"], self.org_id)
        headers = {"X-Organization-ID": self.org_id}
        summary = self.sender.get("/api/v1/ops/members/summary", headers=headers)
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.json()["data"]["effectiveMemberCount"], 1)
        self.assertEqual(summary.json()["data"]["pendingInvitationCount"], 0)
        created = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        invitation = created.json()["data"]
        self.assertEqual(
            self.sender.get("/api/v1/ops/members/summary", headers=headers).json()["data"]["pendingInvitationCount"], 1
        )
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation["invitationId"], clock=lambda: self.now
        )
        token = parse_qs(urlsplit(invitation["acceptancePath"]).fragment)["token"][0]
        accepted = self.receiver.post(
            f"/api/v1/invitations/{invitation['invitationId']}/accept",
            json={"token": token, "identityProofRef": proof.identity_proof_ref},
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(accepted.status_code, 200)
        current = self.sender.get("/api/v1/ops/members/summary", headers=headers)
        self.assertEqual(current.json()["data"]["effectiveMemberCount"], 2)
        self.assertEqual(current.json()["data"]["pendingInvitationCount"], 0)
        roles = current.json()["data"]["roleCounts"]
        self.assertEqual(next(row["count"] for row in roles if row["role"] == "admin"), 2)
        self.assertEqual(next(row["count"] for row in roles if row["role"] == "algorithm"), 0)
        self.assertEqual(next(row["count"] for row in roles if row["role"] == "annotator"), 0)
        self.now = datetime.fromisoformat(self.body["expiresAt"])
        expired = self.sender.get("/api/v1/ops/members/summary", headers=headers)
        self.assertEqual(expired.status_code, 200)
        self.assertEqual(expired.json()["data"]["effectiveMemberCount"], 1)
        self.assertEqual(expired.json()["data"]["totalMemberCount"], 2)
