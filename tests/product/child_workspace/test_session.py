from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from shenban.product.child_workspace.routes import ChildWorkspaceReply
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity import issue_credential
from shenban.product.identity.models import IdentityResponse, Role
from shenban.product.identity.store import secret_digest
from tests.product.child_workspace.support import PATH, WorkspaceCase


class ChildSessionTests(WorkspaceCase):
    def test_adult_activation_replaces_only_this_device_and_child_can_recover_and_exit(self) -> None:
        owner = self.owner()
        child_id = owner.child.child_id
        sibling = self.sibling(owner)
        other, adult = self.other_device(owner.actor_id)
        before = owner.client.get(PATH)
        self.assertEqual(before.status_code, 200)
        inactive = ChildWorkspaceReply.model_validate_json(before.content)
        self.assertIsNone(inactive.data)
        self.assertEqual(self.activity(other, child_id).actor_id, owner.actor_id)
        old_cookie = owner.client.cookies[self.settings.cookie_name]
        result = self.activate(owner.client, child_id, inactive.meta.csrf_token)
        self.assertEqual(result.status_code, 200)
        cookie = result.headers["set-cookie"].lower()
        for attr in ("httponly", "secure", "samesite=strict", "path=/"):
            self.assertTrue(attr in cookie)
        activated = ChildWorkspaceReply.model_validate_json(result.content)
        self.assertTrue(activated.data is not None)
        assert activated.data is not None
        self.assertEqual(activated.data.child_id, child_id)
        self.assertEqual(activated.data.nickname, owner.child.nickname)
        self.assertEqual(activated.data.data_origin, "synthetic")
        self.assertEqual(activated.data.capabilities, ("expression.text", "expression.phrase", "reading"))
        self.assertEqual(
            set(activated.data.model_dump(by_alias=True)),
            {"childId", "nickname", "timezone", "capabilities", "dataOrigin"},
        )
        self.assertNotEqual(activated.meta.session_id, inactive.meta.session_id)
        token = owner.client.cookies[self.settings.cookie_name]
        self.assertFalse(
            old_cookie == token or old_cookie.encode() in result.content or token.encode() in result.content
        )
        self.assertEqual(result.headers["cache-control"], "no-store")
        replay = owner.client.get("/api/v1/me", headers={"cookie": f"{self.settings.cookie_name}={old_cookie}"})
        self.assertEqual(replay.status_code, 401)
        child_me = IdentityResponse.model_validate_json(owner.client.get("/api/v1/me").content).data
        self.assertEqual((child_me.roles, child_me.memberships, child_me.guardian_child_ids), ((Role.CHILD,), (), ()))
        self.assertNotEqual(child_me.user_id, owner.actor_id)
        scope = self.activity(owner.client, child_id)
        self.assertEqual(
            (scope.actor_id, scope.primary_guardian_id, scope.family_id),
            (child_me.user_id, owner.actor_id, owner.child.owner_family_id),
        )
        with self.assertRaises(ProductError):
            self.activity(owner.client, sibling.child_id)
        self.assertEqual(owner.client.get("/api/v1/children").status_code, 403)
        self.assertEqual(owner.client.get(f"/api/v1/children/{sibling.child_id}").status_code, 403)
        self.assertEqual(other.get(f"/api/v1/children/{sibling.child_id}").status_code, 200)
        self.assertEqual(self.activate(owner.client, child_id, owner.csrf).status_code, 403)
        current = ChildWorkspaceReply.model_validate_json(owner.client.get(PATH).content)
        self.assertEqual(current.meta.session_id, activated.meta.session_id)
        self.assertEqual(self.activate(owner.client, sibling.child_id, current.meta.csrf_token).status_code, 403)
        repeated = self.activate(owner.client, child_id, current.meta.csrf_token)
        self.assertEqual(repeated.status_code, 200)
        self.assertNotIn("set-cookie", repeated.headers)
        self.assertEqual(
            ChildWorkspaceReply.model_validate_json(repeated.content).meta.session_id, current.meta.session_id
        )
        with connect(self.settings) as conn:
            row = conn.execute(
                "SELECT digest FROM identity_sessions WHERE session_id=?", (current.meta.session_id,)
            ).fetchone()
            self.assertTrue(row[0] == secret_digest(token))
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM identity_credentials WHERE user_id=?", (child_me.user_id,)
                ).fetchone()[0],
                0,
            )
            self.assertEqual(conn.execute("SELECT count(*) FROM product_child_sessions").fetchone()[0], 1)
        self.assertEqual(
            owner.client.post(
                "/api/v1/session/logout",
                json={"sessionId": adult.meta.session_id},
                headers={"X-CSRF-Token": current.meta.csrf_token},
            ).status_code,
            403,
        )
        self.assertEqual(
            owner.client.post(
                "/api/v1/session/logout",
                json={"sessionId": current.meta.session_id},
                headers={"X-CSRF-Token": current.meta.csrf_token},
            ).status_code,
            204,
        )
        self.assertEqual(owner.client.get(PATH).status_code, 401)
        self.assertEqual(
            owner.client.get(PATH, headers={"Cookie": f"{self.settings.cookie_name}={token}"}).status_code, 401
        )
        renewed = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now)
        login = owner.client.post("/api/v1/session/login", json={"credential": renewed.credential})
        self.assertEqual(login.status_code, 200)
        self.assertEqual(IdentityResponse.model_validate_json(login.content).data.user_id, owner.actor_id)
        self.assertIsNone(ChildWorkspaceReply.model_validate_json(owner.client.get(PATH).content).data)
        self.assertEqual(other.get("/api/v1/me").status_code, 200)

    def test_confirmation_origin_csrf_and_foreign_child_leave_adult_credential_usable(self) -> None:
        owner = self.owner()
        body = {"childId": owner.child.child_id, "confirmed": True}
        for wrong in (False, 1, "true", None):
            self.assertEqual(
                owner.client.post(PATH, json={**body, "confirmed": wrong}, headers=owner.headers()).status_code, 422
            )
        self.assertEqual(
            owner.client.post(PATH, json={"childId": owner.child.child_id}, headers=owner.headers()).status_code, 422
        )
        self.assertEqual(
            owner.client.post(PATH, json={**body, "role": "guardian"}, headers=owner.headers()).status_code, 422
        )
        self.assertEqual(owner.client.post(PATH, json=body).status_code, 403)
        self.assertEqual(
            owner.client.post(
                PATH, json=body, headers={**owner.headers(), "Origin": "https://other.invalid"}
            ).status_code,
            403,
        )
        self.assertEqual(owner.client.get(PATH, params={"childId": owner.child.child_id}).status_code, 422)
        self.assertEqual(self.activate(owner.client, str(uuid4()), owner.csrf).status_code, 404)
        self.assertIsNone(ChildWorkspaceReply.model_validate_json(owner.client.get(PATH).content).data)
        with self.client() as anonymous:
            self.assertEqual(anonymous.get(PATH).status_code, 401)
            self.assertEqual(
                anonymous.post(PATH, json=body, headers={"Referer": "https://testserver/research"}).status_code, 401
            )
        self.assertEqual(owner.client.get("/api/v1/children").status_code, 200)

    def test_concurrent_activation_consumes_only_one_parent_session(self) -> None:
        owner = self.owner()
        token = owner.client.cookies[self.settings.cookie_name]
        barrier = Barrier(2)

        def submit() -> int:
            with self.client() as client:
                barrier.wait(timeout=5)
                response = client.post(
                    PATH,
                    json={"childId": owner.child.child_id, "confirmed": True},
                    headers={"Cookie": f"{self.settings.cookie_name}={token}", "X-CSRF-Token": owner.csrf},
                )
                return int(response.status_code)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit) for _ in range(2)]
            self.assertCountEqual([future.result(timeout=15) for future in futures], [200, 401])
        self.assertEqual(owner.client.get(PATH).status_code, 401)
        with connect(self.settings) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM product_child_sessions").fetchone()[0], 1)

    def test_switch_to_adult_requires_fresh_credential_and_retires_only_replaced_child_cookie(self) -> None:
        owner = self.owner()
        other, second = self.other_device(owner.actor_id)
        self.child_mode(owner)
        self.assertEqual(self.activate(other, owner.child.child_id, second.meta.csrf_token).status_code, 200)
        old = owner.client.cookies[self.settings.cookie_name]
        denied = owner.client.post("/api/v1/session/login", json={"role": "guardian"})
        self.assertEqual(denied.status_code, 422)
        self.assertIsNotNone(ChildWorkspaceReply.model_validate_json(owner.client.get(PATH).content).data)
        credential = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now)
        login = owner.client.post("/api/v1/session/login", json={"credential": credential.credential})
        self.assertEqual(login.status_code, 200)
        self.assertIsNone(ChildWorkspaceReply.model_validate_json(owner.client.get(PATH).content).data)
        self.assertEqual(
            owner.client.get(PATH, headers={"Cookie": f"{self.settings.cookie_name}={old}"}).status_code, 401
        )
        self.assertEqual(other.get(PATH).status_code, 200)
