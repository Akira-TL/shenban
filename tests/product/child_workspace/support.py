from typing import cast
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from httpx import Response

from shenban.product.child_workspace.access import ChildActivity, require_child_activity
from shenban.product.child_workspace.routes import ActivateChild, ChildWorkspaceReply
from shenban.product.children.models import (
    ChildProfile,
    ChildView,
    CreateChildRequest,
    PrepareConsentRequest,
    PreparedConsentView,
)
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.database import connect
from shenban.product.identity import issue_credential
from shenban.product.identity.models import IdentityResponse
from shenban.product.identity.store import IdentityStore
from shenban.product.responses import ApiReply
from tests.product.support import ChildFixture, ProductTestCase

PATH = "/api/v1/session/child"


class WorkspaceCase(ProductTestCase):
    def owner(self) -> ChildFixture:
        return self.registered_child()

    def other_device(self, user_id: str) -> tuple[TestClient, IdentityResponse]:
        device = self.enterContext(self.client())
        issued = issue_credential(self.settings, user_id, clock=lambda: self.now)
        reply = device.post("/api/v1/session/login", json={"credential": issued.credential})
        self.assertEqual(reply.status_code, 200)
        return device, IdentityResponse.model_validate_json(reply.content)

    def sibling(self, owner: ChildFixture) -> ChildView:
        profile = ChildProfile(nickname="第二个合成档案", age_years=7)
        permit = issue_synthetic_permission(self.settings, owner.actor_id, profile, clock=lambda: self.now)
        operation = uuid4()
        headers = owner.headers(str(operation))
        prepare = PrepareConsentRequest(
            operation_id=operation,
            profile=profile,
            verification_ref=permit.verification_ref,
            policy_version=permit.policy_version,
            service=True,
        )
        response = owner.client.post(
            "/api/v1/onboarding/consents", json=prepare.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(response.status_code, 201)
        consent = ApiReply[PreparedConsentView].model_validate_json(response.content).data
        create = CreateChildRequest(
            nickname=profile.nickname,
            age_years=profile.age_years,
            verification_ref=permit.verification_ref,
            consent_id=consent.consent_id,
        )
        response = owner.client.post(
            "/api/v1/children", json=create.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(response.status_code, 201)
        return ApiReply[ChildView].model_validate_json(response.content).data

    def activate(self, device: TestClient, child_id: str, csrf: str) -> Response:
        body = ActivateChild(child_id=UUID(child_id), confirmed=True)
        response = device.post(PATH, json=body.model_dump(mode="json", by_alias=True), headers={"X-CSRF-Token": csrf})
        return cast(Response, response)

    def child_mode(self, owner: ChildFixture) -> ChildWorkspaceReply:
        response = self.activate(owner.client, owner.child.child_id, owner.csrf)
        self.assertEqual(response.status_code, 200)
        reply = ChildWorkspaceReply.model_validate_json(response.content)
        self.assertIsNotNone(reply.data)
        return reply

    def activity(self, device: TestClient, child_id: str) -> ChildActivity:
        store = IdentityStore(self.settings)
        session = store.authenticate(device.cookies.get(self.settings.cookie_name), self.now)
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            return require_child_activity(connection, self.settings, store, session, child_id, self.now)
