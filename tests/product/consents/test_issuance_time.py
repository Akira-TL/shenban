from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.children.models import ConsentView
from shenban.product.consents.issuance.models import ConsentContext, ConsentOperation, CreateConsent
from shenban.product.consents.issuance.service import issue_synthetic_consent_permission
from shenban.product.identity.models import IdentityResponse, Role
from shenban.product.responses import ApiReply
from tests.product.support import ChildFixture, NoSpeech, ProductTestCase


@dataclass
class AdvancingClock:
    current: datetime

    def __call__(self) -> datetime:
        value = self.current
        self.current += timedelta(milliseconds=1)
        return value


class ConsentIssuanceTimeTests(ProductTestCase):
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

    def prepared_submission(self) -> tuple[ChildFixture, CreateConsent, str]:
        fixture = self.registered_child()
        me = fixture.client.get("/api/v1/me")
        self.assertEqual(me.status_code, 200)
        identity = IdentityResponse.model_validate_json(me.content)
        self.assertEqual(identity.data.user_id, fixture.actor_id)
        self.assertEqual(identity.data.identity_provider, "local_research")
        self.assertEqual(identity.data.roles, (Role.GUARDIAN,))
        permission = issue_synthetic_consent_permission(
            self.settings,
            fixture.actor_id,
            fixture.child.child_id,
            "model_improvement",
            clock=self.clock,
        )
        self.assertEqual(permission.identity_provider, identity.data.identity_provider)
        self.assertEqual(permission.identity_subject, identity.data.identity_subject)
        self.assertEqual(permission.child_id, fixture.child.child_id)
        self.assertEqual(permission.purpose, "model_improvement")
        self.assertEqual(permission.data_origin, "synthetic")
        self.assertTrue(permission.guardian_confirmed)
        self.assertEqual(str(UUID(permission.relationship_id)), permission.relationship_id)
        self.assertGreater(permission.relationship_revision, 0)
        context_response = fixture.client.get(
            f"/api/v1/children/{fixture.child.child_id}/consents/context",
            params={"purpose": "model_improvement"},
        )
        self.assertEqual(context_response.status_code, 200)
        context = ApiReply[ConsentContext].model_validate_json(context_response.content)
        self.assertEqual(context.data.child_id, fixture.child.child_id)
        self.assertEqual(context.data.purpose, permission.purpose)
        self.assertEqual(context.data.data_origin, permission.data_origin)
        self.assertEqual(context.data.policy_version, permission.policy_version)
        self.assertEqual(context.data.current_revision, permission.current_revision)
        self.assertIsNone(context.data.current_consent)
        body = CreateConsent(
            purpose=permission.purpose,
            policy_version=permission.policy_version,
            evidence_ref=permission.evidence_ref,
            expires_at=permission.consent_expires_at,
        )
        return fixture, body, str(uuid4())

    def binding(self, reply: ApiReply[ConsentView], fixture: ChildFixture, body: CreateConsent, key: str) -> None:
        self.assertEqual(reply.data.child_id, fixture.child.child_id)
        self.assertEqual(reply.data.guardian_id, fixture.actor_id)
        self.assertEqual(reply.data.created_by, fixture.actor_id)
        self.assertEqual(reply.data.purpose, body.purpose)
        self.assertEqual(reply.data.policy_version, body.policy_version)
        self.assertTrue(reply.data.evidence_ref == body.evidence_ref)
        self.assertEqual(reply.data.data_origin, "synthetic")
        self.assertEqual(reply.meta.operation_id, key)
        self.assertEqual(reply.meta.revision, reply.data.revision)
        self.assertEqual(str(UUID(reply.meta.request_id)), reply.meta.request_id)

    def current(self, fixture: ChildFixture) -> ConsentView:
        response = fixture.client.get(
            f"/api/v1/children/{fixture.child.child_id}/consents/context",
            params={"purpose": "model_improvement"},
        )
        self.assertEqual(response.status_code, 200)
        context = ApiReply[ConsentContext].model_validate_json(response.content)
        value = context.data.current_consent
        assert value is not None
        self.assertEqual(context.data.current_revision, value.revision)
        return value

    def test_creation_response_time_follows_committed_consent(self) -> None:
        fixture, body, key = self.prepared_submission()
        response = fixture.client.post(
            f"/api/v1/children/{fixture.child.child_id}/consents",
            json=body.model_dump(mode="json", by_alias=True),
            headers=fixture.headers(key),
        )
        self.assertEqual(response.status_code, 201)
        reply = ApiReply[ConsentView].model_validate_json(response.content)
        self.binding(reply, fixture, body, key)
        self.assertEqual(response.headers.get("X-Request-ID"), reply.meta.request_id)
        committed = self.current(fixture)
        self.assertTrue(committed == reply.data, "公开GET必须读取同一项已经提交的真实同意")
        self.assertEqual(reply.data.revision, 1)
        self.assertGreaterEqual(reply.meta.server_time, committed.updated_at)

    def test_same_key_retry_keeps_original_fact_and_uses_fresh_response_time(self) -> None:
        fixture, body, key = self.prepared_submission()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        first_response = fixture.client.post(
            path, json=body.model_dump(mode="json", by_alias=True), headers=fixture.headers(key)
        )
        self.assertEqual(first_response.status_code, 201)
        first = ApiReply[ConsentView].model_validate_json(first_response.content)
        self.binding(first, fixture, body, key)
        self.assertGreaterEqual(first.meta.server_time, first.data.updated_at)
        self.clock.current += timedelta(seconds=5)
        retry_response = fixture.client.post(
            path, json=body.model_dump(mode="json", by_alias=True), headers=fixture.headers(key)
        )
        self.assertEqual(retry_response.status_code, 201)
        retry = ApiReply[ConsentView].model_validate_json(retry_response.content)
        self.binding(retry, fixture, body, key)
        self.assertEqual(retry_response.headers.get("X-Request-ID"), retry.meta.request_id)
        self.assertNotEqual(first.meta.request_id, retry.meta.request_id)
        self.assertEqual(first.meta.operation_id, retry.meta.operation_id)
        self.assertEqual(first.data.consent_id, retry.data.consent_id)
        self.assertEqual(first.data.updated_at, retry.data.updated_at)
        self.assertEqual(retry.data.revision, 1)
        self.assertTrue(retry.data == first.data, "同键重试不得改写原同意事实")
        committed = self.current(fixture)
        self.assertTrue(committed == first.data, "重试后当前同意仍须是原事实")
        self.assertGreaterEqual(retry.meta.server_time, committed.updated_at)
        self.assertGreater(retry.meta.server_time, first.meta.server_time)
        operation_response = fixture.client.get(
            f"/api/v1/consent-operations/{key}", params={"childId": fixture.child.child_id}
        )
        self.assertEqual(operation_response.status_code, 200)
        operation = ApiReply[ConsentOperation].model_validate_json(operation_response.content)
        self.assertEqual(operation.data.operation_id, key)
        self.assertEqual(operation.data.child_id, fixture.child.child_id)
        self.assertEqual(operation.data.status, "completed")
        self.assertTrue(operation.data.result == first.data, "原操作回执不得被重试覆盖")
        self.assertGreaterEqual(operation.meta.server_time, operation.data.result.updated_at)
        listed_response = fixture.client.get(path, params={"includeHistory": True})
        self.assertEqual(listed_response.status_code, 200)
        listed = ApiReply[tuple[ConsentView, ...]].model_validate_json(listed_response.content)
        optional = tuple(item for item in listed.data if item.purpose == body.purpose)
        self.assertEqual(len(optional), 1)
        self.assertEqual(optional[0].consent_id, first.data.consent_id)
