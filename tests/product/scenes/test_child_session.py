from uuid import UUID

from shenban.product.child_workspace.routes import ChildWorkspaceReply
from shenban.product.errors import ErrorResponse
from shenban.product.identity.models import IdentityResponse, Role
from shenban.product.responses import ApiReply
from shenban.product.scenes.models import DeleteScene, PatchScene, SceneView
from tests.product.child_workspace.support import WorkspaceCase
from tests.product.scenes.support import SceneInput, SceneTestCase
from tests.product.support import ChildFixture


class ChildSessionSceneTests(SceneTestCase, WorkspaceCase):
    def activated_child(self, owner: ChildFixture) -> ChildFixture:
        device, guardian = self.other_device(owner.actor_id)
        response = self.activate(device, owner.child.child_id, guardian.meta.csrf_token)
        self.assertEqual(response.status_code, 200)
        workspace = ChildWorkspaceReply.model_validate_json(response.content)
        if workspace.data is None:
            self.fail("激活回执缺少儿童")
        self.assertEqual(workspace.data.child_id, owner.child.child_id)
        me = device.get("/api/v1/me")
        self.assertEqual(me.status_code, 200)
        identity = IdentityResponse.model_validate_json(me.content)
        self.assertEqual(identity.meta.session_id, workspace.meta.session_id)
        self.assertEqual(identity.data.roles, (Role.CHILD,))
        self.assertNotEqual(identity.data.user_id, owner.actor_id)
        return ChildFixture(device, identity.data.user_id, workspace.meta.csrf_token, owner.child)

    def test_activated_child_lists_creates_edits_and_deletes_own_scene(self) -> None:
        owner = self.registered_child()
        child = self.activated_child(owner)
        scene = self.create_scene(child, "放学路上", ("请等我一下",))
        self.assertEqual(scene.child_id, UUID(owner.child.child_id))
        self.assertEqual(scene.created_by, UUID(child.actor_id))
        self.assertEqual(self.custom_scenes(child), (scene,))
        self.assertEqual(self.custom_scenes(owner), (scene,))

        target = self.target(scene.scene_id)
        patch = PatchScene(phrases=("我想休息", "请帮帮我"), expected_revision=1)
        saved = child.client.patch(
            target, json=patch.model_dump(mode="json", by_alias=True, exclude_unset=True), headers=child.headers()
        )
        self.assertEqual(saved.status_code, 200)
        updated = ApiReply[SceneView].model_validate_json(saved.content).data
        self.assertEqual(updated.scene_id, scene.scene_id)
        self.assertEqual(updated.phrases, ("我想休息", "请帮帮我"))
        self.assertEqual(updated.revision, 2)
        self.assertEqual(self.custom_scenes(owner), (updated,))

        deletion = DeleteScene(expected_revision=2)
        removed = child.client.request(
            "DELETE", target, json=deletion.model_dump(mode="json", by_alias=True), headers=child.headers()
        )
        self.assertEqual((removed.status_code, removed.content), (204, b""))
        self.assertEqual(self.custom_scenes(child), ())
        self.assertEqual(self.custom_scenes(owner), ())

    def test_activated_child_cannot_list_or_change_a_second_child_of_same_guardian(self) -> None:
        owner = self.registered_child()
        sibling = self.another_child(owner)
        other_scene = self.create_scene(sibling, "棋社", ("我想选白棋",))
        child = self.activated_child(owner)
        own_scene = self.create_scene(child, "美术课", ("我想画画",))
        self.assertEqual(self.custom_scenes(child), (own_scene,))

        path = self.scene_path(sibling)
        target = self.target(other_scene.scene_id)
        creation = SceneInput(name="借书", phrases=("我想借这本书",))
        patch = PatchScene(name="改过的名称", expected_revision=1)
        deletion = DeleteScene(expected_revision=1)
        responses = (
            child.client.get(path),
            child.client.post(path, json=creation, headers=child.headers()),
            child.client.patch(
                target, json=patch.model_dump(mode="json", by_alias=True, exclude_unset=True), headers=child.headers()
            ),
            child.client.request(
                "DELETE", target, json=deletion.model_dump(mode="json", by_alias=True), headers=child.headers()
            ),
        )
        for response in responses:
            with self.subTest(method=response.request.method):
                self.assertEqual(response.status_code, 403)
                self.assertEqual(ErrorResponse.model_validate_json(response.content).error.code, "GRANT_DENIED")
                self.assertNotIn(other_scene.name, response.text)
                self.assertNotIn(other_scene.phrases[0], response.text)
        self.assertEqual(self.custom_scenes(sibling), (other_scene,))
        self.assertEqual(self.custom_scenes(child), (own_scene,))
