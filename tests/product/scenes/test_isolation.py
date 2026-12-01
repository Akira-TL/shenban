from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx import Cookies

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.identity.models import Role
from tests.product.scenes.support import SceneTestCase
from tests.product.support import NoSpeech


class SceneIsolationTests(SceneTestCase):
    def test_anonymous_and_unbound_child_or_admin_labels_do_not_access_private_scenes(self) -> None:
        owner = self.registered_child()
        scene = self.create_scene(owner)
        body = {"name": "私人场景", "phrases": ["只有我的短语"]}
        with self.client() as anonymous:
            self.assertEqual(anonymous.get(self.scene_path(owner)).status_code, 401)
            self.assertEqual(
                anonymous.post(
                    self.scene_path(owner), json=body, headers={"Idempotency-Key": str(uuid4())}
                ).status_code,
                401,
            )
        client, identity = self.role_session(Role.CHILD, Role.ADMIN)
        headers = {
            "X-CSRF-Token": identity.meta.csrf_token,
            "Idempotency-Key": str(uuid4()),
            "X-Child-ID": owner.child.child_id,
            "X-Role": "guardian",
        }
        self.assertEqual(client.get(self.scene_path(owner), headers=headers).status_code, 403)
        self.assertEqual(client.post(self.scene_path(owner), json=body, headers=headers).status_code, 403)
        self.assertEqual(
            client.patch(
                self.target(scene.scene_id), json={"name": "不能修改", "expectedRevision": 1}, headers=headers
            ).status_code,
            403,
        )
        self.assertEqual(self.custom_scenes(owner), (scene,))

    def test_foreign_family_cannot_list_patch_or_delete_private_scenes(self) -> None:
        owner, other = self.registered_child(), self.registered_child()
        scene = self.create_scene(owner)
        target = self.target(scene.scene_id)
        self.assertEqual(other.client.get(self.scene_path(owner)).status_code, 404)
        self.assertEqual(
            other.client.post(
                self.scene_path(owner), json={"name": "外部", "phrases": ["请帮我"]}, headers=other.headers()
            ).status_code,
            404,
        )
        self.assertEqual(
            other.client.patch(
                target, json={"phrases": ["不能覆盖"], "expectedRevision": 1}, headers=other.headers()
            ).status_code,
            404,
        )
        self.assertEqual(
            other.client.request("DELETE", target, json={"expectedRevision": 1}, headers=other.headers()).status_code,
            404,
        )
        self.assertEqual(self.custom_scenes(owner), (scene,))
        self.assertEqual(self.custom_scenes(other), ())
        public = other.client.get("/api/v1/scenes/system")
        self.assertNotIn("图书馆", public.text)

    def test_own_children_have_separate_names_and_operations(self) -> None:
        owner = self.registered_child()
        sibling = self.another_child(owner)
        key = str(uuid4())
        first = self.create_scene(owner, "独立名称", ("第一位儿童",), key=key)
        collision = sibling.client.post(
            self.scene_path(sibling), json={"name": "独立名称", "phrases": ["第一位儿童"]}, headers=sibling.headers(key)
        )
        self.assertEqual(collision.status_code, 409)
        self.assertEqual(collision.json()["error"]["code"], "IDEMPOTENCY_MISMATCH")
        second = self.create_scene(sibling, "独立名称", ("第二位儿童",))
        changed = owner.client.patch(
            self.target(first.scene_id),
            json={"phrases": ["仅修改本人"], "expectedRevision": 1},
            headers=owner.headers(),
        )
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(self.custom_scenes(sibling), (second,))

    def test_service_revocation_blocks_new_reads_writes_and_retries_but_not_public_words(self) -> None:
        owner = self.registered_child()
        key = str(uuid4())
        scene = self.create_scene(owner, key=key)
        self.assertEqual(self.revoke_service(owner).status_code, 200)
        self.assertEqual(owner.client.get(self.scene_path(owner)).status_code, 403)
        self.assertEqual(
            owner.client.post(
                self.scene_path(owner), json={"name": "图书馆", "phrases": ["请帮我找书"]}, headers=owner.headers(key)
            ).status_code,
            403,
        )
        self.assertEqual(
            owner.client.patch(
                self.target(scene.scene_id), json={"name": "不能修改", "expectedRevision": 1}, headers=owner.headers()
            ).status_code,
            403,
        )
        self.assertEqual(
            owner.client.request(
                "DELETE", self.target(scene.scene_id), json={"expectedRevision": 1}, headers=owner.headers()
            ).status_code,
            403,
        )
        self.assertEqual(owner.client.get("/api/v1/scenes/system").status_code, 200)
        self.assertEqual(owner.client.get("/api/v1/scenes/basic-phrases").status_code, 200)

    def test_archived_relation_expired_and_logged_out_sessions_cannot_read(self) -> None:
        owner = self.registered_child()
        self.create_scene(owner)
        archived = owner.client.post(
            f"/api/v1/children/{owner.child.child_id}/archive",
            json={"reason": "结束合成测试", "expectedRevision": owner.child.revision},
            headers=owner.headers(),
        )
        self.assertEqual(archived.status_code, 200)
        self.assertEqual(owner.client.get(self.scene_path(owner)).status_code, 404)
        other = self.registered_child()
        self.now += timedelta(seconds=self.settings.session_ttl_seconds)
        self.assertEqual(other.client.get(self.scene_path(other)).status_code, 401)
        third = self.registered_child()
        identity = third.client.get("/api/v1/me").json()
        old_cookie = Cookies(third.client.cookies)
        logout = third.client.post(
            "/api/v1/session/logout", json={"sessionId": identity["meta"]["sessionId"]}, headers=third.headers()
        )
        self.assertEqual(logout.status_code, 204)
        third.client.cookies.update(old_cookie)
        self.assertEqual(third.client.get(self.scene_path(third)).status_code, 401)

    def test_disabling_synthetic_data_hides_synthetic_child_scenes(self) -> None:
        owner = self.registered_child()
        self.create_scene(owner)
        app = create_app(
            SpeechService(NoSpeech(), self.root / "closed-audio"),
            product_settings=replace(self.settings, allow_synthetic_data=False),
            product_clock=lambda: self.now,
        )
        with TestClient(app, base_url="https://testserver") as client:
            client.cookies.update(owner.client.cookies)
            self.assertEqual(client.get(self.scene_path(owner)).status_code, 404)
            self.assertEqual(client.get("/api/v1/scenes/system").status_code, 200)
