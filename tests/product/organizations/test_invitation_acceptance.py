from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import TypedDict
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from shenban.product.database import connect
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence

from .support import OrganizationInvitationTestCase


class AcceptancePayload(TypedDict):
    token: str
    identityProofRef: str


class InvitationAcceptanceTests(OrganizationInvitationTestCase):
    def pending(self) -> tuple[str, AcceptancePayload]:
        created = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        invitation = created.json()["data"]
        token = parse_qs(urlsplit(invitation["acceptancePath"]).fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation["invitationId"], clock=lambda: self.now
        )
        return invitation["invitationId"], {"token": token, "identityProofRef": proof.identity_proof_ref}

    def test_accepted_members_allow_real_roster_paging_and_reject_reused_scope(self) -> None:
        invitation_id, body = self.pending()
        headers = {"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())}
        self.assertEqual(
            self.receiver.post(f"/api/v1/invitations/{invitation_id}/accept", json=body, headers=headers).status_code,
            200,
        )
        organization = {"X-Organization-ID": self.org_id}
        first = self.sender.get("/api/v1/ops/members", params={"limit": 1}, headers=organization)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(first.json()["data"]), 1)
        self.assertTrue(first.json()["meta"]["hasMore"])
        cursor = first.json()["meta"]["nextCursor"]
        second = self.sender.get("/api/v1/ops/members", params={"cursor": cursor}, headers=organization)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(second.json()["data"]), 1)
        self.assertFalse(second.json()["meta"]["hasMore"])
        self.assertNotEqual(first.json()["data"][0]["membershipId"], second.json()["data"][0]["membershipId"])
        self.assertEqual(
            self.receiver.get("/api/v1/ops/members", params={"cursor": cursor}, headers=organization).status_code, 422
        )
        self.assertEqual(
            self.sender.get(
                "/api/v1/ops/members", params={"cursor": cursor, "status": "active"}, headers=organization
            ).status_code,
            422,
        )
        another = bootstrap_synthetic_organization(
            self.settings,
            "另一分页机构",
            self.administrator.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        self.assertEqual(
            self.sender.get(
                "/api/v1/ops/members",
                params={"cursor": cursor},
                headers={"X-Organization-ID": another.organization.org_id},
            ).status_code,
            422,
        )

    def test_admin_role_in_another_organization_does_not_elevate_a_teacher_membership(self) -> None:
        teacher = self.sender.post(
            "/api/v1/ops/members", json={**self.body, "role": "teacher", "actions": []}, headers=self.headers
        )
        self.assertEqual(teacher.status_code, 201)
        invitation = teacher.json()["data"]
        token = parse_qs(urlsplit(invitation["acceptancePath"]).fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation["invitationId"], clock=lambda: self.now
        )
        self.assertEqual(
            self.receiver.post(
                f"/api/v1/invitations/{invitation['invitationId']}/accept",
                json={"token": token, "identityProofRef": proof.identity_proof_ref},
                headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
            ).status_code,
            200,
        )
        other = bootstrap_synthetic_organization(
            self.settings,
            "另一管理机构",
            self.administrator.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        org_id = other.organization.org_id
        second = self.sender.post(
            "/api/v1/ops/members",
            json={**self.body, "resourceIds": [org_id]},
            headers={**self.headers, "X-Organization-ID": org_id, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(second.status_code, 201)
        invitation = second.json()["data"]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation["invitationId"], clock=lambda: self.now
        )
        token = parse_qs(urlsplit(invitation["acceptancePath"]).fragment)["token"][0]
        self.assertEqual(
            self.receiver.post(
                f"/api/v1/invitations/{invitation['invitationId']}/accept",
                json={"token": token, "identityProofRef": proof.identity_proof_ref},
                headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.receiver.get("/api/v1/ops/members", headers={"X-Organization-ID": org_id}).status_code, 200
        )
        self.assertEqual(
            self.receiver.get("/api/v1/ops/members", headers={"X-Organization-ID": self.org_id}).status_code, 404
        )

    def test_wrong_actor_token_and_proof_do_not_consume_the_valid_acceptance(self) -> None:
        invitation_id, body = self.pending()
        path = f"/api/v1/invitations/{invitation_id}/accept"
        headers = {"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())}
        wrong_actor = self.sender.post(path, json=body, headers={**headers, "X-CSRF-Token": self.csrf})
        self.assertEqual(wrong_actor.status_code, 403)
        self.assertEqual(self.receiver.post(path, json={**body, "token": "x" * 43}, headers=headers).status_code, 404)
        self.assertEqual(
            self.receiver.post(path, json={**body, "identityProofRef": "unissued-proof"}, headers=headers).status_code,
            403,
        )
        self.assertEqual(
            self.receiver.post(path, json=body, headers={**headers, "X-CSRF-Token": "invalid"}).status_code, 403
        )
        self.assertEqual(
            self.receiver.post(path, json=body, headers={"X-CSRF-Token": self.receiver_csrf}).status_code, 422
        )
        self.assertEqual(self.receiver.get("/api/v1/me").json()["data"]["memberships"], [])
        accepted = self.receiver.post(path, json=body, headers=headers)
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(len(self.receiver.get("/api/v1/me").json()["data"]["memberships"]), 1)

    def test_four_concurrent_acceptances_and_app_recovery_return_one_member(self) -> None:
        invitation_id, body = self.pending()
        path = f"/api/v1/invitations/{invitation_id}/accept"
        key = str(uuid4())
        headers = {"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": key}

        def submit(_: int) -> tuple[int, str]:
            response = self.receiver.post(path, json=body, headers=headers)
            return response.status_code, str(response.json().get("data", {}).get("membershipId", ""))

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(submit, range(4)))
        self.assertEqual([status for status, _ in results], [200, 200, 200, 200])
        self.assertEqual(len({identifier for _, identifier in results}), 1)
        with self.client() as restored:
            restored.cookies.update(self.receiver.cookies)
            replayed = restored.post(path, json=body, headers=headers)
            self.assertEqual(replayed.status_code, 200)
            self.assertEqual(replayed.json()["data"]["membershipId"], results[0][1])
            mismatch = restored.post(path, json={**body, "identityProofRef": "different-proof"}, headers=headers)
            self.assertEqual(mismatch.status_code, 409)
        duplicate_key = str(uuid4())
        duplicate_headers = {**headers, "Idempotency-Key": duplicate_key}
        duplicate = self.receiver.post(path, json=body, headers=duplicate_headers)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json()["data"]["membershipId"], results[0][1])
        different = self.receiver.post(
            path, json={**body, "identityProofRef": "changed-reference"}, headers=duplicate_headers
        )
        self.assertEqual(different.status_code, 409)
        audits = self.sender.get(
            "/api/v1/audit-events", params={"limit": 100}, headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(sum(event["action"] == "member_invitation.accepted" for event in audits.json()["data"]), 1)
        self.assertEqual(sum(event["action"] == "membership.accepted" for event in audits.json()["data"]), 1)

    def test_exact_expiry_and_changed_inviter_revision_reject_acceptance(self) -> None:
        invitation_id, body = self.pending()
        path = f"/api/v1/invitations/{invitation_id}/accept"
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_memberships SET revision = revision + 1 WHERE membership_id = ?",
                (self.seeded.membership.membership_id,),
            )
        headers = {"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())}
        self.assertEqual(self.receiver.post(path, json=body, headers=headers).status_code, 409)
        self.assertEqual(self.receiver.get("/api/v1/me").json()["data"]["memberships"], [])
        current = self.sender.get(
            f"/api/v1/ops/member-invitations/{invitation_id}", headers={"X-Organization-ID": self.org_id}
        )
        self.now = datetime.fromisoformat(current.json()["data"]["expiresAt"])
        self.assertEqual(self.receiver.post(path, json=body, headers=headers).status_code, 410)
        self.assertEqual(self.receiver.get("/api/v1/me").json()["data"]["memberships"], [])

    def test_replay_does_not_restore_a_member_suspended_in_stored_state(self) -> None:
        invitation_id, body = self.pending()
        path = f"/api/v1/invitations/{invitation_id}/accept"
        headers = {"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())}
        accepted = self.receiver.post(path, json=body, headers=headers)
        self.assertEqual(accepted.status_code, 200)
        membership_id = accepted.json()["data"]["membershipId"]
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_memberships SET status = 'suspended', revision = revision + 1 WHERE membership_id = ?",
                (membership_id,),
            )
        replayed = self.receiver.post(path, json=body, headers={**headers, "Idempotency-Key": str(uuid4())})
        self.assertEqual(replayed.status_code, 200)
        self.assertEqual(replayed.json()["data"]["membershipId"], membership_id)
        actual = self.receiver.get("/api/v1/me").json()["data"]["memberships"]
        self.assertEqual(len(actual), 1)
        self.assertEqual(actual[0]["status"], "suspended")

    def test_identity_matched_acceptance_creates_one_member_and_preserves_the_account(self) -> None:
        created = self.sender.post(
            "/api/v1/ops/members", json={**self.body, "name": "邀请中的称呼"}, headers=self.headers
        )
        self.assertEqual(created.status_code, 201)
        invitation = created.json()["data"]
        token = parse_qs(urlsplit(invitation["acceptancePath"]).fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation["invitationId"], clock=lambda: self.now
        )
        key = str(uuid4())
        headers = {"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": key}
        body = {"token": token, "identityProofRef": proof.identity_proof_ref}
        path = f"/api/v1/invitations/{invitation['invitationId']}/accept"
        accepted = self.receiver.post(path, json=body, headers=headers)
        self.assertEqual(accepted.status_code, 200)
        result = accepted.json()["data"]
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["acceptedBy"], self.recipient.user_id)
        self.assertEqual(result["targetId"], self.org_id)
        self.assertEqual(result["operationId"], key)
        current = self.receiver.get("/api/v1/me")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["data"]["displayName"], "受邀账号")
        self.assertEqual(len(current.json()["data"]["memberships"]), 1)
        member = current.json()["data"]["memberships"][0]
        self.assertEqual(member["membershipId"], result["membershipId"])
        self.assertEqual(member["orgId"], self.org_id)
        self.assertEqual(member["status"], "active")
        self.assertEqual(member["role"], "admin")
        retried = self.receiver.post(path, json=body, headers=headers)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.json()["data"]["membershipId"], result["membershipId"])
        roster = self.sender.get("/api/v1/ops/members", headers={"X-Organization-ID": self.org_id})
        self.assertEqual(len(roster.json()["data"]), 2)
        record = self.sender.get(
            f"/api/v1/ops/member-invitations/{invitation['invitationId']}", headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(record.json()["data"]["status"], "accepted")
