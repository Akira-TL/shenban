from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.children.models import (
    ChildProfile,
    ChildView,
    CreateChildRequest,
    OnboardingOperation,
    PrepareConsentRequest,
    PreparedConsentView,
)
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, Role
from shenban.product.responses import ApiReply
from tests.product.support import NoSpeech, ProductTestCase


@dataclass
class AdvancingClock:
    current: datetime

    def __call__(self) -> datetime:
        value = self.current
        self.current += timedelta(milliseconds=1)
        return value


@dataclass(frozen=True)
class PreparedCreation:
    client: TestClient
    session: IdentityResponse
    body: CreateChildRequest
    key: str

    def headers(self) -> dict[str, str]:
        return {"X-CSRF-Token": self.session.meta.csrf_token, "Idempotency-Key": self.key}


class ChildCreateResponseTimeTests(ProductTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.clock = AdvancingClock(self.now)

    def client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "audio"),
                product_settings=self.settings,
                product_clock=self.clock,
            ),
            base_url="https://testserver",
        )

    def prepared_creation(self) -> PreparedCreation:
        actor = provision_identity(self.settings, "建档响应时间测试", (Role.GUARDIAN,), clock=self.clock)
        profile = ChildProfile(nickname="时钟测试儿童", age_years=6)
        permission = issue_synthetic_permission(self.settings, actor.user_id, profile, clock=self.clock)
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        login = client.post(
            "/api/v1/session/login",
            json=LoginRequest(credential=actor.credential).model_dump(mode="json", by_alias=True),
        )
        self.assertEqual(login.status_code, 200, login.text)
        session = IdentityResponse.model_validate_json(login.content)
        self.assertEqual(session.data.user_id, actor.user_id)
        key = str(uuid4())
        preparation = PrepareConsentRequest(
            operation_id=UUID(key),
            profile=profile,
            verification_ref=permission.verification_ref,
            policy_version=permission.policy_version,
            service=True,
        )
        headers = {"X-CSRF-Token": session.meta.csrf_token, "Idempotency-Key": key}
        response = client.post(
            "/api/v1/onboarding/consents",
            json=preparation.model_dump(mode="json", by_alias=True),
            headers=headers,
        )
        self.assertEqual(response.status_code, 201, response.text)
        prepared = ApiReply[PreparedConsentView].model_validate_json(response.content)
        body = CreateChildRequest(
            nickname=profile.nickname,
            age_years=profile.age_years,
            verification_ref=permission.verification_ref,
            consent_id=prepared.data.consent_id,
        )
        return PreparedCreation(client, session, body, key)

    def test_first_response_time_is_not_before_the_committed_child(self) -> None:
        prepared = self.prepared_creation()
        response = prepared.client.post(
            "/api/v1/children",
            json=prepared.body.model_dump(mode="json", by_alias=True),
            headers=prepared.headers(),
        )
        self.assertEqual(response.status_code, 201, response.text)
        reply = ApiReply[ChildView].model_validate_json(response.content)
        current_response = prepared.client.get(f"/api/v1/children/{reply.data.child_id}")
        self.assertEqual(current_response.status_code, 200, current_response.text)
        current = ApiReply[ChildView].model_validate_json(current_response.content)
        self.assertEqual(reply.data, current.data)
        self.assertEqual(reply.data.created_by, prepared.session.data.user_id)
        self.assertEqual(reply.meta.revision, 1)
        self.assertEqual(response.headers.get("X-Request-ID"), reply.meta.request_id)
        self.assertGreaterEqual(reply.meta.server_time, current.data.updated_at)

    def test_same_key_retry_refreshes_response_time_without_changing_business_facts(self) -> None:
        prepared = self.prepared_creation()
        first_response = prepared.client.post(
            "/api/v1/children",
            json=prepared.body.model_dump(mode="json", by_alias=True),
            headers=prepared.headers(),
        )
        self.assertEqual(first_response.status_code, 201, first_response.text)
        first = ApiReply[ChildView].model_validate_json(first_response.content)
        self.assertGreaterEqual(first.meta.server_time, first.data.updated_at)
        self.clock.current += timedelta(seconds=5)
        retried_response = prepared.client.post(
            "/api/v1/children",
            json=prepared.body.model_dump(mode="json", by_alias=True),
            headers=prepared.headers(),
        )
        self.assertEqual(retried_response.status_code, 201, retried_response.text)
        retried = ApiReply[ChildView].model_validate_json(retried_response.content)
        self.assertEqual(retried.data, first.data)
        self.assertGreaterEqual(retried.meta.server_time, retried.data.updated_at)
        self.assertGreater(retried.meta.server_time, first.meta.server_time)
        self.assertNotEqual(retried.meta.request_id, first.meta.request_id)
        self.assertEqual(retried_response.headers.get("X-Request-ID"), retried.meta.request_id)
        self.assertEqual(retried.meta.revision, first.meta.revision)
        current_response = prepared.client.get(f"/api/v1/children/{first.data.child_id}")
        self.assertEqual(current_response.status_code, 200, current_response.text)
        self.assertEqual(ApiReply[ChildView].model_validate_json(current_response.content).data, first.data)
        listed_response = prepared.client.get("/api/v1/children")
        self.assertEqual(listed_response.status_code, 200, listed_response.text)
        listed = ApiReply[tuple[ChildView, ...]].model_validate_json(listed_response.content)
        self.assertEqual(listed.data, (first.data,))
        operation_response = prepared.client.get(f"/api/v1/onboarding/operations/{prepared.key}")
        self.assertEqual(operation_response.status_code, 200, operation_response.text)
        operation = ApiReply[OnboardingOperation].model_validate_json(operation_response.content)
        self.assertEqual(operation.data.operation_id, prepared.key)
        self.assertEqual(operation.data.child_id, first.data.child_id)
        self.assertEqual(operation.data.status, "completed")
