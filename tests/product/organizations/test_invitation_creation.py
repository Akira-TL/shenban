import hmac
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import TypedDict
from uuid import uuid4

from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role

from .support import OrganizationInvitationTestCase


class InvalidInvitationPatch(TypedDict, total=False):
    role: str
    resourceIds: list[str]
    actions: list[str] | list[int]
    expiresAt: str
    inviteeContact: str


class InvitationCreationEdges(OrganizationInvitationTestCase):
    def test_receipt_survives_app_recreation_and_other_payloads_cannot_replace_it(self) -> None:
        created = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        first = created.json()["data"]
        self.assertEqual(created.json()["meta"]["operationId"], self.key)
        with self.client() as restored:
            restored.cookies.update(self.sender.cookies)
            retried = restored.post("/api/v1/ops/members", json=self.body, headers=self.headers)
            self.assertEqual(retried.status_code, 201)
            self.assertEqual(retried.json()["data"]["invitationId"], first["invitationId"])
            self.assertTrue(hmac.compare_digest(retried.json()["data"]["acceptancePath"], first["acceptancePath"]))
            receipt = restored.get(f"/api/v1/member-invitation-operations/{self.key}", params={"orgId": self.org_id})
            self.assertEqual(receipt.status_code, 200)
            self.assertEqual(receipt.json()["data"]["result"]["invitationId"], first["invitationId"])
            self.assertFalse("acceptancePath" in receipt.json()["data"]["result"])
        changed = self.sender.post(
            "/api/v1/ops/members", json={**self.body, "name": "另一个称呼"}, headers=self.headers
        )
        self.assertEqual(changed.status_code, 409)
        self.assertEqual(changed.json()["error"]["code"], "IDEMPOTENCY_MISMATCH")
        duplicate = self.sender.post(
            "/api/v1/ops/members", json=self.body, headers={**self.headers, "Idempotency-Key": str(uuid4())}
        )
        self.assertEqual(duplicate.status_code, 409)
        foreign = self.receiver.get(f"/api/v1/member-invitation-operations/{self.key}", params={"orgId": self.org_id})
        self.assertEqual(foreign.status_code, 403)
        current = self.sender.get(
            f"/api/v1/ops/member-invitations/{first['invitationId']}", headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["data"]["name"], "受邀账号")
        self.assertFalse("acceptancePath" in current.json()["data"])

    def test_four_concurrent_requests_create_one_pending_invitation(self) -> None:
        def submit(_: int) -> tuple[int, str]:
            response = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
            return response.status_code, str(response.json().get("data", {}).get("invitationId", ""))

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(submit, range(4)))
        self.assertEqual([status for status, _ in results], [201, 201, 201, 201])
        self.assertEqual(len({identifier for _, identifier in results}), 1)
        audits = self.sender.get(
            "/api/v1/audit-events", params={"limit": 100}, headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(audits.status_code, 200)
        self.assertEqual(sum(event["action"] == "member_invitation.created" for event in audits.json()["data"]), 1)
        self.assertNotIn(self.body["inviteeContact"], audits.text)

    def test_invalid_fields_scope_and_recipient_do_not_create_members(self) -> None:
        cases: tuple[tuple[InvalidInvitationPatch, int, str], ...] = (
            ({"role": "child"}, 422, "role"),
            ({"role": "guardian"}, 422, "role"),
            ({"resourceIds": []}, 422, "resourceIds"),
            ({"resourceIds": ["invalid"]}, 422, "resourceIds"),
            ({"actions": ["*"]}, 422, "actions"),
            ({"actions": [1]}, 422, "actions"),
            ({"expiresAt": "2026-12-01T09:00:00"}, 422, "expiresAt"),
            ({"expiresAt": "9999-12-31T23:59:59-14:00"}, 422, "expiresAt"),
            ({"inviteeContact": "local_research:invalid"}, 422, "inviteeContact"),
        )
        for patch, status, field in cases:
            with self.subTest(field=field):
                response = self.sender.post("/api/v1/ops/members", json={**self.body, **patch}, headers=self.headers)
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["error"]["fieldErrors"][0]["field"], field)
        for permission_patch in (
            {"actions": ["audio.read"]},
            {"resourceIds": [str(uuid4())]},
            {"inviteeContact": f"local_research:{uuid4()}"},
        ):
            self.assertEqual(
                self.sender.post(
                    "/api/v1/ops/members", json={**self.body, **permission_patch}, headers=self.headers
                ).status_code,
                403,
            )
        self.assertEqual(
            self.sender.post(
                "/api/v1/ops/members",
                json=self.body,
                headers={"X-Organization-ID": self.org_id, "X-CSRF-Token": self.csrf},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.sender.post(
                "/api/v1/ops/members", json=self.body, headers={**self.headers, "X-CSRF-Token": "invalid"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.sender.post(
                "/api/v1/ops/members", json=self.body, headers={**self.headers, "X-Organization-ID": str(uuid4())}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.receiver.post(
                "/api/v1/ops/members", json=self.body, headers={**self.headers, "X-CSRF-Token": self.receiver_csrf}
            ).status_code,
            403,
        )
        child = provision_identity(self.settings, "受限儿童账号", (Role.CHILD,), clock=lambda: self.now)
        self.assertEqual(
            self.sender.post(
                "/api/v1/ops/members",
                json={**self.body, "inviteeContact": f"local_research:{child.user_id}"},
                headers=self.headers,
            ).status_code,
            403,
        )
        created = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(self.receiver.get("/api/v1/me").json()["data"]["memberships"], [])

    def test_expired_invitation_is_not_restored_by_replaying_create_receipt(self) -> None:
        created = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        first = created.json()["data"]
        self.now = datetime.fromisoformat(first["expiresAt"]) + timedelta(microseconds=1)
        original = self.sender.get(
            f"/api/v1/ops/member-invitations/{first['invitationId']}", headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(original.status_code, 200)
        self.assertEqual(original.json()["data"]["status"], "expired")
        retried = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(retried.status_code, 201)
        self.assertEqual(retried.json()["data"]["invitationId"], first["invitationId"])
        self.assertIsNone(retried.json()["data"]["acceptancePath"])
        renewed = self.sender.post(
            "/api/v1/ops/members",
            json={**self.body, "expiresAt": (self.now + timedelta(hours=1)).isoformat()},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(renewed.status_code, 201)
        self.assertNotEqual(renewed.json()["data"]["invitationId"], first["invitationId"])
        self.assertEqual(self.receiver.get("/api/v1/me").json()["data"]["memberships"], [])
