from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence

from .support import OrganizationInvitationTestCase


class InvitationRevocationTests(OrganizationInvitationTestCase):
    def created(self) -> str:
        response = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(response.status_code, 201)
        return str(response.json()["data"]["invitationId"])

    def test_concurrent_revocation_and_app_recovery_keep_one_event(self) -> None:
        invitation_id = self.created()
        path = f"/api/v1/ops/member-invitations/{invitation_id}/revoke"
        headers = {**self.headers, "Idempotency-Key": str(uuid4())}
        body = {"reason": "撤销并重新核对", "expectedRevision": 1}

        def submit(_: int) -> tuple[int, int]:
            response = self.sender.post(path, json=body, headers=headers)
            return response.status_code, int(response.json().get("data", {}).get("revision", 0))

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(submit, range(4)))
        self.assertEqual(results, [(200, 2)] * 4)
        with self.client() as restored:
            restored.cookies.update(self.sender.cookies)
            self.assertEqual(restored.post(path, json=body, headers=headers).status_code, 200)
            changed = restored.post(path, json={**body, "reason": "不同载荷"}, headers=headers)
            self.assertEqual(changed.status_code, 409)
            self.assertEqual(changed.json()["error"]["code"], "IDEMPOTENCY_MISMATCH")
        duplicate = self.sender.post(
            path, json={**body, "expectedRevision": 2}, headers={**headers, "Idempotency-Key": str(uuid4())}
        )
        self.assertEqual(duplicate.status_code, 409)
        audits = self.sender.get(
            "/api/v1/audit-events", params={"limit": 100}, headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(sum(item["action"] == "member_invitation.revoked" for item in audits.json()["data"]), 1)
        renewed = self.sender.post(
            "/api/v1/ops/members", json=self.body, headers={**self.headers, "Idempotency-Key": str(uuid4())}
        )
        self.assertEqual(renewed.status_code, 201)
        self.assertNotEqual(renewed.json()["data"]["invitationId"], invitation_id)

    def test_revoke_does_not_need_signing_key_and_rejects_foreign_scope_and_bad_version(self) -> None:
        invitation_id = self.created()
        path = f"/api/v1/ops/member-invitations/{invitation_id}/revoke"
        body = {"reason": "停止待接受邀请", "expectedRevision": 1}
        headers = {**self.headers, "Idempotency-Key": str(uuid4())}
        for patch in ({"reason": " "}, {"expectedRevision": 0}, {"expectedRevision": True}):
            self.assertEqual(self.sender.post(path, json={**body, **patch}, headers=headers).status_code, 422)
        stale = self.sender.post(path, json={**body, "expectedRevision": 2}, headers=headers)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["error"]["currentRevision"], 1)
        self.assertEqual(
            self.receiver.post(path, json=body, headers={**headers, "X-CSRF-Token": self.receiver_csrf}).status_code,
            403,
        )
        self.assertEqual(
            self.sender.post(path, json=body, headers={**headers, "X-Organization-ID": str(uuid4())}).status_code, 404
        )
        self.assertEqual(
            self.sender.post(path, json=body, headers={**headers, "X-CSRF-Token": "wrong"}).status_code, 403
        )
        with self.client() as anonymous:
            self.assertEqual(anonymous.post(path, json=body, headers=headers).status_code, 401)
        (self.settings.database_path.parent / "local-invitation-key").chmod(0o644)
        revoked = self.sender.post(path, json=body, headers=headers)
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(revoked.json()["data"]["status"], "revoked")

    def test_expired_invitation_cannot_be_reopened_by_revocation(self) -> None:
        invitation_id = self.created()
        current = self.sender.get(
            f"/api/v1/ops/member-invitations/{invitation_id}", headers={"X-Organization-ID": self.org_id}
        )
        self.now = datetime.fromisoformat(current.json()["data"]["expiresAt"])
        revoked = self.sender.post(
            f"/api/v1/ops/member-invitations/{invitation_id}/revoke",
            json={"reason": "已经到期", "expectedRevision": 1},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(revoked.status_code, 410)
        self.assertEqual(self.receiver.get("/api/v1/me").json()["data"]["memberships"], [])

    def test_confirmed_revocation_blocks_issued_token_and_stable_create_replay(self) -> None:
        created = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        invitation = created.json()["data"]
        token = parse_qs(urlsplit(invitation["acceptancePath"]).fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation["invitationId"], clock=lambda: self.now
        )
        path = f"/api/v1/ops/member-invitations/{invitation['invitationId']}/revoke"
        headers = {**self.headers, "Idempotency-Key": str(uuid4())}
        body = {"reason": "重新确认机构权限", "expectedRevision": 1}
        revoked = self.sender.post(path, json=body, headers=headers)
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(revoked.json()["data"]["status"], "revoked")
        self.assertEqual(revoked.json()["data"]["revision"], 2)
        retried = self.sender.post(path, json=body, headers=headers)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.json()["data"], revoked.json()["data"])
        accepted = self.receiver.post(
            f"/api/v1/invitations/{invitation['invitationId']}/accept",
            json={"token": token, "identityProofRef": proof.identity_proof_ref},
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(accepted.status_code, 410)
        self.assertEqual(self.receiver.get("/api/v1/me").json()["data"]["memberships"], [])
        original = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(original.status_code, 201)
        self.assertIsNone(original.json()["data"]["acceptancePath"])

    def test_accepted_invitation_rejects_revoke_without_disabling_the_member(self) -> None:
        response = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(response.status_code, 201)
        invitation = response.json()["data"]
        token = parse_qs(urlsplit(invitation["acceptancePath"]).fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation["invitationId"], clock=lambda: self.now
        )
        accepted = self.receiver.post(
            f"/api/v1/invitations/{invitation['invitationId']}/accept",
            json={"token": token, "identityProofRef": proof.identity_proof_ref},
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(accepted.status_code, 200)
        revoked = self.sender.post(
            f"/api/v1/ops/member-invitations/{invitation['invitationId']}/revoke",
            json={"reason": "已接受需走成员停用", "expectedRevision": 2},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(revoked.status_code, 409)
        self.assertEqual(self.receiver.get("/api/v1/me").json()["data"]["memberships"][0]["status"], "active")
