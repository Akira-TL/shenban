from typing import TypedDict
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from httpx import Response

from shenban.product.children.models import ChildProfile, ChildView, CreateChildRequest, PrepareConsentRequest
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, Role
from shenban.product.responses import ApiReply
from shenban.product.scenes.models import SceneView
from tests.product.support import ChildFixture, ProductTestCase


class SceneInput(TypedDict):
    name: str
    phrases: tuple[str, ...]


class SceneTestCase(ProductTestCase):
    def scene_path(self, owner: ChildFixture) -> str:
        return f"/api/v1/children/{owner.child.child_id}/scenes"

    def create_scene(
        self,
        owner: ChildFixture,
        name: str = "图书馆",
        phrases: tuple[str, ...] = ("请帮我找书",),
        *,
        key: str | None = None,
    ) -> SceneView:
        body = SceneInput(name=name, phrases=phrases)
        response = owner.client.post(self.scene_path(owner), json=body, headers=owner.headers(key))
        self.assertEqual(response.status_code, 201, response.text)
        return ApiReply[SceneView].model_validate(response.json()).data

    def custom_scenes(self, owner: ChildFixture) -> tuple[SceneView, ...]:
        response = owner.client.get(self.scene_path(owner))
        self.assertEqual(response.status_code, 200, response.text)
        scenes = ApiReply[tuple[SceneView, ...]].model_validate(response.json()).data
        return tuple(item for item in scenes if item.source == "custom")

    def another_child(self, owner: ChildFixture) -> ChildFixture:
        profile = ChildProfile(nickname="另一个合成儿童", age_years=7)
        permit = issue_synthetic_permission(self.settings, owner.actor_id, profile, clock=lambda: self.now)
        preparation = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=permit.verification_ref,
            policy_version=permit.policy_version,
            service=True,
        )
        headers = owner.headers(str(preparation.operation_id))
        prepared = owner.client.post(
            "/api/v1/onboarding/consents", json=preparation.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(prepared.status_code, 201)
        create = CreateChildRequest(
            nickname=profile.nickname,
            age_years=profile.age_years,
            verification_ref=permit.verification_ref,
            consent_id=prepared.json()["data"]["consentId"],
        )
        response = owner.client.post(
            "/api/v1/children", json=create.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(response.status_code, 201)
        child = ApiReply[ChildView].model_validate(response.json()).data
        return ChildFixture(owner.client, owner.actor_id, owner.csrf, child)

    def role_session(self, *roles: Role) -> tuple[TestClient, IdentityResponse]:
        issued = provision_identity(self.settings, "合成角色测试", roles, clock=lambda: self.now)
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        response = client.post("/api/v1/session/login", json={"credential": issued.credential})
        self.assertEqual(response.status_code, 200)
        return client, IdentityResponse.model_validate(response.json())

    def revoke_service(self, owner: ChildFixture) -> Response:
        response = owner.client.get(f"/api/v1/children/{owner.child.child_id}/consents")
        self.assertEqual(response.status_code, 200)
        consent = next(item for item in response.json()["data"] if item["purpose"] == "service")
        result: Response = owner.client.post(
            f"/api/v1/consents/{consent['consentId']}/revoke",
            json={"reason": "停止合成测试服务", "expectedRevision": consent["revision"]},
            headers=owner.headers(),
        )
        return result

    def target(self, scene_id: UUID) -> str:
        return f"/api/v1/scenes/{scene_id}"
