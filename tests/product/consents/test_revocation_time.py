from datetime import datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.children.models import ConsentView
from shenban.product.consents.models import ConsentImpactJob, RevokeConsent, RevokedConsent
from shenban.product.responses import ApiReply
from tests.product.support import ChildFixture, NoSpeech, ProductTestCase


class ConsentRevocationTimeTests(ProductTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.current_time = self.now

    def advancing_clock(self) -> datetime:
        self.current_time += timedelta(milliseconds=1)
        return self.current_time

    def client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "audio"),
                product_settings=self.settings,
                product_clock=self.advancing_clock,
            ),
            base_url="https://testserver",
        )

    def consents(self, fixture: ChildFixture) -> tuple[ConsentView, ...]:
        response = fixture.client.get(
            f"/api/v1/children/{fixture.child.child_id}/consents", params={"includeHistory": True}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[tuple[ConsentView, ...]].model_validate_json(response.content).data

    def job(self, fixture: ChildFixture, job_id: str) -> ConsentImpactJob:
        response = fixture.client.get(f"/api/v1/jobs/{job_id}")
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[ConsentImpactJob].model_validate_json(response.content).data

    def test_revocation_response_time_follows_the_persisted_consent_and_disposal_job(self) -> None:
        fixture = self.registered_child(model_improvement=True)
        before = self.consents(fixture)
        target = next(item for item in before if item.purpose == "model_improvement")
        service = next(item for item in before if item.purpose == "service")
        body = RevokeConsent(reason="单独撤回模型改进", expected_revision=target.revision)
        response = fixture.client.post(
            f"/api/v1/consents/{target.consent_id}/revoke",
            json=body.model_dump(mode="json", by_alias=True),
            headers=fixture.headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        reply = ApiReply[RevokedConsent].model_validate_json(response.content)
        after = self.consents(fixture)
        stored = next(item for item in after if item.consent_id == target.consent_id)
        self.assertIsNotNone(stored.revoked_at)
        self.assertEqual(stored.updated_at, reply.data.updated_at)
        self.assertEqual(reply.meta.revision, 2)
        self.assertEqual(response.headers.get("X-Request-ID"), reply.meta.request_id)
        self.assertEqual(next(item for item in after if item.purpose == "service"), service)
        job = self.job(fixture, reply.data.impact_job_id)
        self.assertEqual(job.status, "queued")
        self.assertIsNone(job.progress)
        self.assertGreaterEqual(reply.meta.server_time, stored.updated_at)
        self.assertGreaterEqual(reply.meta.server_time, job.created_at)

    def test_same_key_retry_keeps_the_original_revocation_and_job(self) -> None:
        fixture = self.registered_child(model_improvement=True)
        target = next(item for item in self.consents(fixture) if item.purpose == "model_improvement")
        body = RevokeConsent(reason="原标识重试撤回", expected_revision=target.revision)
        key = str(uuid4())
        replies: list[ApiReply[RevokedConsent]] = []
        for _ in range(2):
            response = fixture.client.post(
                f"/api/v1/consents/{target.consent_id}/revoke",
                json=body.model_dump(mode="json", by_alias=True),
                headers=fixture.headers(key),
            )
            self.assertEqual(response.status_code, 200, response.text)
            replies.append(ApiReply[RevokedConsent].model_validate_json(response.content))
        first, repeated = replies
        self.assertEqual(first.data, repeated.data)
        self.assertEqual(first.meta.revision, repeated.meta.revision)
        self.assertEqual(repeated.data.revision, 2)
        self.assertNotEqual(first.meta.request_id, repeated.meta.request_id)
        self.assertGreaterEqual(first.meta.server_time, first.data.updated_at)
        self.assertGreater(repeated.meta.server_time, first.meta.server_time)
        self.assertGreaterEqual(repeated.meta.server_time, repeated.data.updated_at)
        self.assertEqual(self.job(fixture, first.data.impact_job_id).job_id, repeated.data.impact_job_id)
