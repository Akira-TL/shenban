from dataclasses import replace
from datetime import timedelta

from shenban.product.child_workspace.routes import ChildWorkspaceReply
from shenban.product.children.models import ConsentView
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity import issue_credential, provision_identity
from shenban.product.identity.models import IdentityResponse, Role
from shenban.product.responses import ApiReply
from tests.product.child_workspace.support import PATH, WorkspaceCase


class ChildAuthorityTests(WorkspaceCase):
    def test_service_withdrawal_blocks_bound_reads_and_writes_but_logout_still_works(self) -> None:
        owner = self.owner()
        child_id = owner.child.child_id
        other, adult = self.other_device(owner.actor_id)
        consents = other.get(f"/api/v1/children/{child_id}/consents")
        self.assertEqual(consents.status_code, 200)
        service = next(
            x
            for x in ApiReply[tuple[ConsentView, ...]].model_validate_json(consents.content).data
            if x.purpose == "service"
        )
        active = self.child_mode(owner)
        result = other.post(
            f"/api/v1/consents/{service.consent_id}/revoke",
            json={"reason": "合成授权撤回", "expectedRevision": service.revision},
            headers={**owner.headers(), "X-CSRF-Token": adult.meta.csrf_token},
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(owner.client.get(PATH).status_code, 403)
        self.assertEqual(self.activate(owner.client, child_id, active.meta.csrf_token).status_code, 403)
        self.assertEqual(owner.client.get(f"/api/v1/children/{child_id}/bookshelf").status_code, 403)
        response = owner.client.post(
            f"/api/v1/children/{child_id}/scenes",
            json={"name": "撤回后提交", "phrases": ["合成短语"]},
            headers={**owner.headers(), "X-CSRF-Token": active.meta.csrf_token},
        )
        self.assertEqual(response.status_code, 403)
        with self.assertRaises(ProductError):
            self.activity(owner.client, child_id)
        self.assertEqual(self.activate(other, child_id, adult.meta.csrf_token).status_code, 403)
        self.assertEqual(
            owner.client.post(
                "/api/v1/session/logout",
                json={"sessionId": active.meta.session_id},
                headers={"X-CSRF-Token": active.meta.csrf_token},
            ).status_code,
            204,
        )
        self.assertEqual(owner.client.get("/api/v1/me").status_code, 401)

    def test_archiving_primary_relationship_removes_child_access_from_existing_cookie(self) -> None:
        owner = self.owner()
        other, adult = self.other_device(owner.actor_id)
        self.child_mode(owner)
        response = other.post(
            f"/api/v1/children/{owner.child.child_id}/archive",
            json={"reason": "合成关联归档", "expectedRevision": owner.child.revision},
            headers={**owner.headers(), "X-CSRF-Token": adult.meta.csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(owner.client.get(PATH).status_code, 404)
        with self.assertRaises(ProductError):
            self.activity(owner.client, owner.child.child_id)

    def test_session_uses_earliest_consent_deadline_and_expires_at_exact_instant(self) -> None:
        owner = self.owner()
        deadline = self.now + timedelta(minutes=2)
        with connect(self.settings) as conn:
            conn.execute(
                "UPDATE product_consents SET expires_at=? WHERE child_id=? AND purpose='service'",
                (deadline.timestamp(), owner.child.child_id),
            )
        active = self.child_mode(owner)
        self.assertEqual(active.meta.session_expires_at, deadline)
        self.now = deadline - timedelta(microseconds=1)
        self.assertEqual(owner.client.get(PATH).status_code, 200)
        self.now = deadline
        self.assertEqual(owner.client.get(PATH).status_code, 401)

    def test_shortened_current_authorization_caps_identity_and_workspace_metadata(self) -> None:
        owner = self.owner()
        self.child_mode(owner)
        deadline = self.now + timedelta(minutes=1)
        with connect(self.settings) as conn:
            conn.execute(
                "UPDATE product_consents SET expires_at=? WHERE child_id=? AND purpose='service'",
                (deadline.timestamp(), owner.child.child_id),
            )
        me = IdentityResponse.model_validate_json(owner.client.get("/api/v1/me").content)
        current = ChildWorkspaceReply.model_validate_json(owner.client.get(PATH).content)
        self.assertEqual((me.meta.session_expires_at, current.meta.session_expires_at), (deadline, deadline))
        self.now = deadline
        self.assertEqual(owner.client.get("/api/v1/me").status_code, 403)
        self.assertEqual(owner.client.get(PATH).status_code, 403)

    def test_parent_session_limit_is_preserved_when_another_device_activates_same_child(self) -> None:
        owner = self.owner()
        deadline = ChildWorkspaceReply.model_validate_json(owner.client.get(PATH).content).meta.session_expires_at
        self.now += timedelta(minutes=30)
        other, adult = self.other_device(owner.actor_id)
        self.assertEqual(self.child_mode(owner).meta.session_expires_at, deadline)
        second = self.activate(other, owner.child.child_id, adult.meta.csrf_token)
        self.assertEqual(second.status_code, 200)
        self.assertGreater(ChildWorkspaceReply.model_validate_json(second.content).meta.session_expires_at, deadline)
        self.assertEqual(
            self.activity(owner.client, owner.child.child_id).actor_id,
            self.activity(other, owner.child.child_id).actor_id,
        )
        self.now = deadline
        self.assertEqual(owner.client.get(PATH).status_code, 401)
        self.assertEqual(other.get(PATH).status_code, 200)

    def test_old_unbound_child_account_and_changed_roles_cannot_supply_authority(self) -> None:
        owner = self.owner()
        issued = provision_identity(self.settings, "旧合成儿童账号", (Role.CHILD, Role.ADMIN), clock=lambda: self.now)
        with self.client() as legacy:
            login = legacy.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(login.status_code, 200)
            old = IdentityResponse.model_validate_json(login.content)
            self.assertEqual(legacy.get(PATH).status_code, 403)
            self.assertEqual(self.activate(legacy, owner.child.child_id, old.meta.csrf_token).status_code, 403)
            with self.assertRaises(ProductError):
                self.activity(legacy, owner.child.child_id)
        self.child_mode(owner)
        actor = self.activity(owner.client, owner.child.child_id).actor_id
        separate = issue_credential(self.settings, actor, clock=lambda: self.now)
        with self.client() as unbound:
            result = unbound.post("/api/v1/session/login", json={"credential": separate.credential})
            self.assertEqual(result.status_code, 403)
            self.assertNotIn("set-cookie", result.headers)
        with connect(self.settings) as conn:
            conn.execute("INSERT INTO identity_roles(user_id,role) VALUES (?, 'guardian')", (actor,))
        self.assertEqual(owner.client.get("/api/v1/children").status_code, 403)
        self.assertEqual(owner.client.get(PATH).status_code, 403)
        with self.assertRaises(ProductError):
            self.activity(owner.client, owner.child.child_id)

    def test_binding_does_not_follow_new_relationship_or_consent_revision(self) -> None:
        owner = self.owner()
        self.child_mode(owner)
        with connect(self.settings) as conn:
            conn.execute("UPDATE guardian_children SET revision=revision+1 WHERE guardian_id=?", (owner.actor_id,))
        self.assertEqual(owner.client.get(PATH).status_code, 403)
        other, current = self.other_device(owner.actor_id)
        self.assertEqual(self.activate(other, owner.child.child_id, current.meta.csrf_token).status_code, 200)
        with connect(self.settings) as conn:
            conn.execute(
                "UPDATE product_consents SET revision=revision+1 WHERE child_id=? AND purpose='service'",
                (owner.child.child_id,),
            )
        self.assertEqual(other.get(PATH).status_code, 403)

    def test_origin_switch_and_suspended_parent_fail_closed(self) -> None:
        owner = self.owner()
        self.child_mode(owner)
        token = owner.client.cookies[self.settings.cookie_name]
        prior = self.settings
        self.settings = replace(prior, allow_synthetic_data=False)
        with self.client() as formal:
            result = formal.get(PATH, headers={"Cookie": f"{self.settings.cookie_name}={token}"})
            self.assertEqual(result.status_code, 404)
        self.settings = prior
        with connect(self.settings) as conn:
            conn.execute(
                "UPDATE identity_users SET identity_subject='changed-subject' WHERE user_id=?", (owner.actor_id,)
            )
        self.assertEqual(owner.client.get(PATH).status_code, 403)
        with connect(self.settings) as conn:
            conn.execute("UPDATE identity_users SET status='suspended' WHERE user_id=?", (owner.actor_id,))
        self.assertEqual(owner.client.get(PATH).status_code, 401)

    def test_existing_database_requires_new_explicit_activation(self) -> None:
        owner = self.owner()
        token = owner.client.cookies[self.settings.cookie_name]
        with connect(self.settings) as connection:
            connection.execute("DROP TABLE product_child_sessions")
            connection.execute("DROP TABLE product_child_principals")
        with self.client() as upgraded:
            upgraded.headers["Cookie"] = f"{self.settings.cookie_name}={token}"
            result = upgraded.get(PATH)
            self.assertEqual(result.status_code, 200)
            state = ChildWorkspaceReply.model_validate_json(result.content)
            self.assertIsNone(state.data)
            with connect(self.settings) as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM product_child_principals").fetchone()[0], 0)
            self.assertEqual(self.activate(upgraded, owner.child.child_id, state.meta.csrf_token).status_code, 200)
