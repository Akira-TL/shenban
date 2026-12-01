from datetime import timedelta
from uuid import uuid4

from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization

from ..support import ProductTestCase


class MemberInvitationTests(ProductTestCase):
    def test_creating_invitation_does_not_create_an_active_member(self) -> None:
        administrator = provision_identity(self.settings, "邀请管理员", (Role.ADMIN,), clock=lambda: self.now)
        recipient = provision_identity(self.settings, "受邀账号", (Role.GUARDIAN,), clock=lambda: self.now)
        organization = bootstrap_synthetic_organization(
            self.settings,
            "邀请事务测试",
            administrator.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        with self.client() as sender, self.client() as receiver:
            signed = sender.post("/api/v1/session/login", json={"credential": administrator.credential})
            self.assertEqual(signed.status_code, 200)
            self.assertEqual(
                receiver.post("/api/v1/session/login", json={"credential": recipient.credential}).status_code, 200
            )
            headers = {
                "X-Organization-ID": organization.organization.org_id,
                "X-CSRF-Token": signed.json()["meta"]["csrfToken"],
                "Idempotency-Key": str(uuid4()),
            }
            body = {
                "inviteeContact": f"local_research:{recipient.user_id}",
                "name": "受邀账号",
                "role": "admin",
                "resourceIds": [organization.organization.org_id],
                "actions": ["members.read", "members.invite", "members.update", "audit.read"],
                "expiresAt": (self.now + timedelta(hours=1)).isoformat(),
            }
            created = sender.post("/api/v1/ops/members", json=body, headers=headers)
            self.assertEqual(created.status_code, 201)
            result = created.json()["data"]
            self.assertEqual(result["status"], "invited")
            self.assertIsNone(result["acceptedBy"])
            self.assertIsNone(result["membershipId"])
            self.assertTrue(result["acceptancePath"].startswith("/invitations/accept#"))
            self.assertEqual(result["deliveryStatus"], "not_sent")
            self.assertNotIn("inviteeContact", result)
            self.assertEqual(receiver.get("/api/v1/me").json()["data"]["memberships"], [])
            members = sender.get("/api/v1/ops/members", headers={"X-Organization-ID": organization.organization.org_id})
            self.assertEqual(len(members.json()["data"]), 1)
            retried = sender.post("/api/v1/ops/members", json=body, headers=headers)
            self.assertEqual(retried.status_code, 201)
            self.assertEqual(retried.json()["data"]["invitationId"], result["invitationId"])
            self.assertEqual(retried.json()["data"]["acceptancePath"], result["acceptancePath"])
