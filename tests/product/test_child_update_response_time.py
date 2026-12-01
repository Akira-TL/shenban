from datetime import datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.children.models import ChildView
from shenban.product.children.mutations.models import ChildOperation, ProfilePatch
from shenban.product.responses import ApiReply

from .support import NoSpeech, ProductTestCase


class ChildUpdateResponseTimeTests(ProductTestCase):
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

    def test_response_time_follows_the_persisted_profile_update(self) -> None:
        fixture = self.registered_child()
        body = ProfilePatch(nickname="已更新的孩子", expected_revision=1)
        key = str(uuid4())
        response = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}",
            json=body.model_dump(mode="json", by_alias=True, exclude_unset=True),
            headers=fixture.headers(key),
        )
        self.assertEqual(response.status_code, 200, response.text)
        reply = ApiReply[ChildView].model_validate_json(response.content)
        stored_response = fixture.client.get(f"/api/v1/children/{fixture.child.child_id}")
        self.assertEqual(stored_response.status_code, 200, stored_response.text)
        stored = ApiReply[ChildView].model_validate_json(stored_response.content)
        self.assertEqual(reply.data, stored.data)
        self.assertEqual(reply.data.nickname, "已更新的孩子")
        self.assertEqual(reply.meta.revision, 2)
        self.assertEqual(reply.meta.operation_id, key)
        self.assertEqual(response.headers.get("X-Request-ID"), reply.meta.request_id)
        self.assertGreater(reply.data.updated_at, fixture.child.updated_at)
        self.assertGreaterEqual(reply.meta.server_time, stored.data.updated_at)

    def test_same_key_retry_keeps_the_original_update_and_uses_a_fresh_response_time(self) -> None:
        fixture = self.registered_child()
        body = ProfilePatch(nickname="重试不再改写", expected_revision=1)
        key = str(uuid4())
        replies: list[ApiReply[ChildView]] = []
        for _ in range(2):
            response = fixture.client.patch(
                f"/api/v1/children/{fixture.child.child_id}",
                json=body.model_dump(mode="json", by_alias=True, exclude_unset=True),
                headers=fixture.headers(key),
            )
            self.assertEqual(response.status_code, 200, response.text)
            replies.append(ApiReply[ChildView].model_validate_json(response.content))
        first, repeated = replies
        self.assertEqual(first.data, repeated.data)
        self.assertEqual(first.meta.operation_id, repeated.meta.operation_id)
        self.assertEqual(repeated.meta.revision, 2)
        self.assertNotEqual(first.meta.request_id, repeated.meta.request_id)
        self.assertGreater(repeated.meta.server_time, first.meta.server_time)
        self.assertGreaterEqual(first.meta.server_time, first.data.updated_at)
        self.assertGreaterEqual(repeated.meta.server_time, repeated.data.updated_at)
        operation_response = fixture.client.get(f"/api/v1/child-operations/{key}")
        self.assertEqual(operation_response.status_code, 200, operation_response.text)
        operation = ApiReply[ChildOperation].model_validate_json(operation_response.content)
        self.assertEqual(operation.data.result, first.data)
