from datetime import timedelta
from typing import Literal
from uuid import UUID, uuid4

from shenban.product.children.models import ConsentView
from shenban.product.grants.models import GrantView, SaveGrant
from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.responses import ApiReply

from ..support import ProductTestCase


class GrantCase(ProductTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.registered_child()
        admin = provision_identity(self.settings, "授权对象管理员", (Role.ADMIN,), clock=lambda: self.now)
        self.organizations = tuple(
            bootstrap_synthetic_organization(
                self.settings, name, admin.user_id, self.now + timedelta(days=2), uuid4(), clock=lambda: self.now
            ).organization
            for name in ("康复协同机构", "学校协同机构")
        )
        consents = self.owner.client.get(f"/api/v1/children/{self.owner.child.child_id}/consents")
        self.assertEqual(consents.status_code, 200)
        values = ApiReply[tuple[ConsentView, ...]].model_validate_json(consents.content).data
        self.consent_id = next(item.consent_id for item in values if item.purpose == "service")

    def path(self, index: int = 0) -> str:
        return f"/api/v1/children/{self.owner.child.child_id}/grants/{self.organizations[index].org_id}"

    def body(self, revision: int = 0, status: Literal["configured", "active", "revoked"] = "configured") -> SaveGrant:
        return SaveGrant(
            subject_type="organization",
            scopes=("report.read",),
            purposes=("service",),
            consent_id=UUID(self.consent_id),
            expires_at=self.now + timedelta(days=1),
            status=status,
            expected_revision=revision,
        )

    def save(self, body: SaveGrant, index: int = 0, key: str | None = None) -> ApiReply[GrantView]:
        response = self.owner.client.put(
            self.path(index), json=body.model_dump(mode="json", by_alias=True), headers=self.owner.headers(key)
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[GrantView].model_validate_json(response.content)
