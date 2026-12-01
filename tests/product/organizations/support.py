from datetime import timedelta
from typing import TypedDict
from uuid import uuid4

from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization

from ..support import ProductTestCase


class InvitationPayload(TypedDict):
    inviteeContact: str
    name: str
    role: str
    resourceIds: list[str]
    actions: list[str]
    expiresAt: str


class OrganizationInvitationTestCase(ProductTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.administrator = provision_identity(self.settings, "邀请管理员", (Role.ADMIN,), clock=lambda: self.now)
        self.recipient = provision_identity(self.settings, "受邀账号", (Role.GUARDIAN,), clock=lambda: self.now)
        self.seeded = bootstrap_synthetic_organization(
            self.settings,
            "邀请事务测试",
            self.administrator.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        self.org_id = self.seeded.organization.org_id
        self.sender, self.receiver = self.client(), self.client()
        for client in (self.sender, self.receiver):
            client.__enter__()
            self.addCleanup(client.__exit__, None, None, None)
        sender = self.sender.post("/api/v1/session/login", json={"credential": self.administrator.credential})
        receiver = self.receiver.post("/api/v1/session/login", json={"credential": self.recipient.credential})
        self.assertEqual(sender.status_code, 200)
        self.assertEqual(receiver.status_code, 200)
        self.key = str(uuid4())
        self.csrf = str(sender.json()["meta"]["csrfToken"])
        self.receiver_csrf = str(receiver.json()["meta"]["csrfToken"])
        self.headers = {"X-Organization-ID": self.org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": self.key}
        self.body: InvitationPayload = {
            "inviteeContact": f"local_research:{self.recipient.user_id}",
            "name": "受邀账号",
            "role": "admin",
            "resourceIds": [self.org_id],
            "actions": ["members.read", "members.invite", "members.update", "audit.read"],
            "expiresAt": (self.now + timedelta(hours=1)).isoformat(),
        }
