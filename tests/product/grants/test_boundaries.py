import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TypedDict
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.database import connect
from shenban.product.grants.models import GrantOperation, GrantView
from shenban.product.responses import ApiReply

from ..support import NoSpeech
from .support import GrantCase


class InvalidGrantFields(TypedDict, total=False):
    scopes: list[str]
    status: str
    expiresAt: str
    expectedRevision: bool


class GrantBoundaryTests(GrantCase):
    def test_operation_recovery_is_bound_to_the_original_object_and_key(self) -> None:
        key = str(uuid4())
        first = self.save(self.body(), key=key)
        second = self.save(self.body(), 1, key=key)
        self.assertNotEqual(first.data.grant_id, second.data.grant_id)
        self.assertEqual(first.meta.operation_id, key)
        path = f"/api/v1/children/{self.owner.child.child_id}/grant-operations/{key}"
        for index, expected in enumerate((first, second)):
            response = self.owner.client.get(
                path,
                params={
                    "subjectType": "organization",
                    "subjectId": self.organizations[index].org_id,
                },
            )
            self.assertEqual(response.status_code, 200)
            result = ApiReply[GrantOperation].model_validate_json(response.content).data
            self.assertEqual(result.result, expected.data)
        denied = self.owner.client.get(path, params={"subjectType": "organization", "subjectId": str(uuid4())})
        self.assertEqual(denied.status_code, 404)

    def test_same_key_concurrency_has_one_revision_history_and_event(self) -> None:
        key = str(uuid4())

        def submit(_: int) -> tuple[int, GrantView]:
            response = self.owner.client.put(
                self.path(), json=self.body().model_dump(mode="json", by_alias=True), headers=self.owner.headers(key)
            )
            self.assertEqual(response.status_code, 200, response.text)
            return response.status_code, ApiReply[GrantView].model_validate_json(response.content).data

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = tuple(executor.map(submit, range(4)))
        self.assertEqual({value.grant_id for _, value in results}, {results[0][1].grant_id})
        self.assertEqual({value.revision for _, value in results}, {1})
        with connect(self.settings) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM product_grant_history").fetchone()[0], 1)
            self.assertEqual(
                connection.execute("SELECT count(*) FROM product_outbox WHERE event_type = 'grant.changed'").fetchone()[
                    0
                ],
                1,
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE product_grant_history SET revision = 5")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM product_grant_history")

    def test_unconsented_optional_purpose_and_implicit_plan_write_are_denied(self) -> None:
        improvement = self.body().model_copy(update={"purposes": ("service", "model_improvement")})
        response = self.owner.client.put(
            self.path(), json=improvement.model_dump(mode="json", by_alias=True), headers=self.owner.headers()
        )
        self.assertEqual(response.status_code, 403)
        plan = self.body().model_copy(update={"scopes": ("plan.write",)})
        self.save(plan)
        activate = plan.model_copy(update={"status": "active", "expected_revision": 1})
        denied = self.owner.client.put(
            self.path(), json=activate.model_dump(mode="json", by_alias=True), headers=self.owner.headers()
        )
        self.assertEqual(denied.status_code, 422)
        confirmed = self.save(activate.model_copy(update={"confirm_plan_write": True})).data
        self.assertEqual(confirmed.authorization.scopes if confirmed.authorization else (), ("plan.write",))

    def test_consent_withdrawal_blocks_projection_but_does_not_prevent_revocation(self) -> None:
        self.save(self.body())
        self.save(self.body(1, "active"))
        revoke = self.owner.client.post(
            f"/api/v1/consents/{self.consent_id}/revoke",
            json={"reason": "停止当前儿童的数据处理", "expectedRevision": 1},
            headers=self.owner.headers(),
        )
        self.assertEqual(revoke.status_code, 200, revoke.text)
        response = self.owner.client.get(self.path(), params={"subjectType": "organization"})
        self.assertEqual(response.status_code, 200)
        current = ApiReply[GrantView].model_validate_json(response.content).data
        self.assertEqual(
            (current.effective_status, current.effective_scopes, current.effective_purposes), ("blocked", (), ())
        )
        revoked = self.save(self.body(2, "revoked")).data
        self.assertEqual((revoked.status, revoked.authorization), ("revoked", None))

    def test_cursor_is_bound_to_actor_and_child_and_invalid_input_is_not_a_write(self) -> None:
        first, second = self.save(self.body()).data, self.save(self.body(), 1).data
        path = f"/api/v1/children/{self.owner.child.child_id}/grants"
        page = self.owner.client.get(path, params={"limit": 1})
        self.assertEqual(page.status_code, 200)
        reply = ApiReply[tuple[GrantView, ...]].model_validate_json(page.content)
        self.assertTrue(reply.meta.has_more)
        self.assertEqual(len(reply.data), 1)
        following = self.owner.client.get(path, params={"limit": 1, "cursor": reply.meta.next_cursor})
        self.assertEqual(following.status_code, 200)
        next_page = ApiReply[tuple[GrantView, ...]].model_validate_json(following.content)
        self.assertFalse(next_page.meta.has_more)
        self.assertEqual({value.grant_id for value in reply.data + next_page.data}, {first.grant_id, second.grant_id})
        another = self.registered_child()
        denied = another.client.get(
            f"/api/v1/children/{another.child.child_id}/grants",
            params={
                "cursor": reply.meta.next_cursor,
            },
        )
        self.assertEqual(denied.status_code, 422)
        patches: tuple[InvalidGrantFields, ...] = (
            {"scopes": []},
            {"status": "expired"},
            {"expiresAt": self.now.isoformat()},
            {"expectedRevision": True},
            {"scopes": ["audio.read", "audio.read"]},
        )
        for patch in patches:
            with self.subTest(patch=patch):
                payload = self.body(1).model_dump(mode="json", by_alias=True) | patch
                response = self.owner.client.put(self.path(), json=payload, headers=self.owner.headers())
                self.assertEqual(response.status_code, 422)

    def test_synthetic_disabled_hides_existing_grants_and_metadata_follows_commit(self) -> None:
        saved = self.save(self.body()).data
        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"),
            product_settings=replace(self.settings, allow_synthetic_data=False),
            product_clock=lambda: self.now,
        )
        with TestClient(app, base_url="https://testserver") as closed:
            closed.cookies.update(self.owner.client.cookies)
            response = closed.get(self.path(), params={"subjectType": "organization"})
            self.assertEqual(response.status_code, 404)

        def advancing_clock() -> datetime:
            self.now += timedelta(milliseconds=1)
            return self.now

        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"),
            product_settings=self.settings,
            product_clock=advancing_clock,
        )
        with TestClient(app, base_url="https://testserver") as current:
            current.cookies.update(self.owner.client.cookies)
            response = current.put(
                self.path(),
                json=self.body(saved.revision, "active")
                .model_copy(update={"expires_at": saved.expires_at})
                .model_dump(mode="json", by_alias=True),
                headers=self.owner.headers(),
            )
            self.assertEqual(response.status_code, 200)
            reply = ApiReply[GrantView].model_validate_json(response.content)
            self.assertEqual(reply.meta.server_time, self.now)
            self.assertGreaterEqual(reply.meta.server_time, reply.data.updated_at)

    def test_unknown_recipient_does_not_invalidate_the_guardians_session(self) -> None:
        path = f"/api/v1/children/{self.owner.child.child_id}/grant-context"
        response = self.owner.client.get(path, params={"subjectType": "person", "subjectId": str(uuid4())})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.owner.client.get("/api/v1/me").status_code, 200)

    def test_controlled_private_receipt_mismatch_is_rejected(self) -> None:
        saved = self.save(self.body())
        self.assertIsNotNone(saved.meta.operation_id)
        path = f"/api/v1/children/{self.owner.child.child_id}/grant-operations/{saved.meta.operation_id}"
        params = {"subjectType": "organization", "subjectId": self.organizations[0].org_id}
        response = self.owner.client.get(path, params=params)
        self.assertEqual(response.status_code, 200)
        original = ApiReply[GrantOperation].model_validate_json(response.content).data
        corrupt = original.model_copy(update={"result": original.result.model_copy(update={"child_id": str(uuid4())})})
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_grant_operations SET result_json = ? WHERE operation_id = ?",
                (corrupt.model_dump_json(by_alias=True), saved.meta.operation_id),
            )
        denied = self.owner.client.get(path, params=params)
        self.assertEqual(denied.status_code, 503)
        self.assertNotIn("grantId", denied.text)
