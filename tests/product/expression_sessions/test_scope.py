from uuid import UUID, uuid4

from shenban.product.consents.issuance.models import CreateConsent
from shenban.product.consents.issuance.service import issue_synthetic_consent_permission
from shenban.product.identity.models import IdentityResponse, Role
from tests.product.child_workspace.support import WorkspaceCase
from tests.product.expression_sessions.support import ExpressionBody, ExpressionCase, operation, path
from tests.product.support import ChildFixture


class ExpressionScopeTests(ExpressionCase, WorkspaceCase):
    def test_activated_child_is_limited_to_one_child_and_only_the_creator_has_the_operation(self) -> None:
        owner = self.registered_child()
        sibling = self.another_child(owner)
        outsider = self.registered_child()
        device, adult = self.other_device(owner.actor_id)
        active = self.child_mode(ChildFixture(device, owner.actor_id, adult.meta.csrf_token, owner.child))
        identity = IdentityResponse.model_validate_json(device.get("/api/v1/me").content)
        self.assertEqual(identity.data.roles, (Role.CHILD,))
        child = ChildFixture(device, identity.data.user_id, active.meta.csrf_token, owner.child)
        scene = self.daily(child)
        choice = self.choices(child, scene.scene_id).phrases[0]
        key = str(uuid4())
        body = ExpressionBody(source="phrase", sceneId=str(scene.scene_id), phraseId=str(choice.phrase_id))
        first = self.created(child, body, key)
        self.assertEqual((first.created_by, first.source_text), (UUID(child.actor_id), "我想喝水"))
        current = f"{path(child.child.child_id)}/{first.session_id}"
        original = operation(child.child.child_id, key)
        self.assertEqual((device.get(current).status_code, device.get(original).status_code), (200, 200))
        self.assertEqual((owner.client.get(current).status_code, owner.client.get(original).status_code), (200, 404))
        self.assertEqual(
            (outsider.client.get(current).status_code, outsider.client.get(original).status_code), (404, 404)
        )
        sibling_path = path(sibling.child.child_id)
        self.assertEqual(device.post(sibling_path, json=body, headers=child.headers(key)).status_code, 403)
        self.assertEqual(device.get(f"{sibling_path}/{first.session_id}").status_code, 403)
        self.assertEqual(device.get(operation(sibling.child.child_id, key)).status_code, 403)
        self.assertEqual(owner.client.get(f"{sibling_path}/{first.session_id}").status_code, 404)
        private = self.create_scene(sibling, "另一个儿童的画室", ("请给我画笔",))
        wrong_scene = ExpressionBody(source="text", sceneId=str(private.scene_id), text="原始输入")
        self.assertEqual(self.post(child, wrong_scene).status_code, 404)
        hidden = device.get(f"{self.scene_path(child)}/{private.scene_id}/phrases")
        self.assertEqual(hidden.status_code, 404)
        self.assertNotIn(private.name, hidden.text)

    def test_service_withdrawal_and_later_new_consent_do_not_restore_an_old_session(self) -> None:
        owner = self.registered_child()
        scene = self.daily(owner)
        body = ExpressionBody(source="text", sceneId=str(scene.scene_id), text="只属于原同意的表达")
        key = str(uuid4())
        first = self.created(owner, body, key)
        current = f"{path(owner.child.child_id)}/{first.session_id}"
        original = operation(owner.child.child_id, key)
        self.assertEqual(self.revoke_service(owner).status_code, 200)
        self.assertEqual(owner.client.get(current).status_code, 403)
        self.assertEqual(owner.client.get(original).status_code, 403)
        self.assertEqual(self.post(owner, body, key).status_code, 403)
        self.assertEqual(owner.client.get(f"{self.scene_path(owner)}/{scene.scene_id}/phrases").status_code, 403)
        evidence = issue_synthetic_consent_permission(
            self.settings, owner.actor_id, owner.child.child_id, "service", clock=lambda: self.now
        )
        grant = CreateConsent(
            purpose="service", policy_version=evidence.policy_version, evidence_ref=evidence.evidence_ref
        )
        renewed = owner.client.post(
            f"/api/v1/children/{owner.child.child_id}/consents",
            json=grant.model_dump(mode="json", by_alias=True),
            headers=owner.headers(),
        )
        self.assertEqual(renewed.status_code, 201)
        self.assertEqual(self.post(owner, body, key).status_code, 403)
        self.assertEqual(owner.client.get(original).status_code, 403)
        self.assertEqual(owner.client.get(current).status_code, 403)
        self.assertNotEqual(self.created(owner, body).session_id, first.session_id)
