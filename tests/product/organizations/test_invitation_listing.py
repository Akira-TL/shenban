from datetime import datetime
from uuid import uuid4

from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization

from .support import OrganizationInvitationTestCase


class InvitationListingTests(OrganizationInvitationTestCase):
    def pair(self) -> tuple[str, str]:
        first = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(first.status_code, 201)
        other = provision_identity(self.settings, "第二受邀账号", (Role.GUARDIAN,), clock=lambda: self.now)
        second = self.sender.post(
            "/api/v1/ops/members",
            json={**self.body, "inviteeContact": f"local_research:{other.user_id}"},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(second.status_code, 201)
        return first.json()["data"]["invitationId"], second.json()["data"]["invitationId"]

    def test_filters_current_expiry_and_revoked_invites_are_real(self) -> None:
        first_id, second_id = self.pair()
        headers = {"X-Organization-ID": self.org_id}
        revoked = self.sender.post(
            f"/api/v1/ops/member-invitations/{first_id}/revoke",
            json={"reason": "撤销第一份邀请", "expectedRevision": 1},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(revoked.status_code, 200)
        pending = self.sender.get(
            "/api/v1/ops/member-invitations", params={"status": "invited", "q": "管理员"}, headers=headers
        )
        self.assertEqual(pending.status_code, 200)
        self.assertEqual([value["invitationId"] for value in pending.json()["data"]], [second_id])
        only_revoked = self.sender.get("/api/v1/ops/member-invitations", params={"status": "revoked"}, headers=headers)
        self.assertEqual([value["invitationId"] for value in only_revoked.json()["data"]], [first_id])
        empty = self.sender.get("/api/v1/ops/member-invitations", params={"q": "没有这个受邀人"}, headers=headers)
        self.assertEqual(empty.json()["data"], [])
        current = self.sender.get(f"/api/v1/ops/member-invitations/{second_id}", headers=headers)
        self.now = datetime.fromisoformat(current.json()["data"]["expiresAt"])
        expired = self.sender.get("/api/v1/ops/member-invitations", params={"status": "expired"}, headers=headers)
        self.assertEqual(expired.status_code, 200)
        self.assertEqual([value["invitationId"] for value in expired.json()["data"]], [second_id])

    def test_cursor_scope_and_inputs_are_checked_on_each_page(self) -> None:
        self.pair()
        path = "/api/v1/ops/member-invitations"
        headers = {"X-Organization-ID": self.org_id}
        first = self.sender.get(path, params={"limit": 1}, headers=headers)
        self.assertTrue(first.json()["meta"]["hasMore"])
        cursor = first.json()["meta"]["nextCursor"]
        self.assertEqual(
            self.sender.get(path, params={"cursor": cursor, "status": "invited"}, headers=headers).status_code, 422
        )
        second_org = bootstrap_synthetic_organization(
            self.settings,
            "另一邀请列表机构",
            self.administrator.user_id,
            self.seeded.membership.expires_at,
            uuid4(),
            clock=lambda: self.now,
        )
        self.assertEqual(
            self.sender.get(
                path, params={"cursor": cursor}, headers={"X-Organization-ID": second_org.organization.org_id}
            ).status_code,
            422,
        )
        self.assertEqual(self.receiver.get(path, headers=headers).status_code, 403)
        for params in (
            {"cursor": ""},
            {"cursor": "bad%"},
            {"cursor": "x" * 2049},
            {"q": "a" * 101},
            {"role": "child"},
            {"status": "active"},
            {"limit": 0},
            {"limit": 101},
        ):
            self.assertEqual(self.sender.get(path, params=params, headers=headers).status_code, 422)
        self.assertEqual(self.sender.get(path, params={"limit": 100}, headers=headers).status_code, 200)

    def test_real_pending_invites_use_twenty_item_pages_and_equal_time_stable_order(self) -> None:
        identifiers: set[str] = set()
        for index in range(25):
            target = (
                self.recipient
                if index == 0
                else provision_identity(self.settings, f"分页受邀账号{index}", (Role.GUARDIAN,), clock=lambda: self.now)
            )
            response = self.sender.post(
                "/api/v1/ops/members",
                json={**self.body, "inviteeContact": f"local_research:{target.user_id}"},
                headers={**self.headers, "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 201)
            identifiers.add(response.json()["data"]["invitationId"])
        headers = {"X-Organization-ID": self.org_id}
        first = self.sender.get("/api/v1/ops/member-invitations", headers=headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(first.json()["data"]), 20)
        self.assertTrue(first.json()["meta"]["hasMore"])
        second = self.sender.get(
            "/api/v1/ops/member-invitations", params={"cursor": first.json()["meta"]["nextCursor"]}, headers=headers
        )
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(second.json()["data"]), 5)
        self.assertFalse(second.json()["meta"]["hasMore"])
        self.assertIsNone(second.json()["meta"]["nextCursor"])
        actual = [item["invitationId"] for item in first.json()["data"] + second.json()["data"]]
        self.assertEqual(actual, sorted(identifiers, reverse=True))
        self.assertTrue(all("acceptancePath" not in item for item in first.json()["data"]))
