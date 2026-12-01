from datetime import timedelta
from uuid import UUID

from shenban.product.responses import ApiReply
from shenban.product.scenes.models import DeleteScene, PatchScene, SceneView
from tests.product.scenes.support import SceneInput
from tests.product.support import ProductTestCase


class SceneManagementTests(ProductTestCase):
    def test_owner_can_save_update_and_delete_only_the_current_child_scene(self) -> None:
        owner = self.registered_child()
        path = f"/api/v1/children/{owner.child.child_id}/scenes"
        headers = owner.headers()
        body = SceneInput(name="  图书馆  ", phrases=(" 请帮我找书 ", "我想安静地看书"))
        created = owner.client.post(path, json=body, headers=headers)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["data"]["name"], "图书馆")
        self.assertEqual(created.json()["data"]["phrases"], ["请帮我找书", "我想安静地看书"])
        first = ApiReply[SceneView].model_validate(created.json())
        self.assertEqual(first.meta.operation_id, headers["Idempotency-Key"])
        self.assertEqual(first.data.child_id, UUID(owner.child.child_id))
        self.assertEqual(first.data.created_by, UUID(owner.actor_id))
        self.assertEqual(first.data.data_origin, "synthetic")
        self.assertEqual(first.data.created_at, self.now)
        self.assertEqual(first.data.updated_at, self.now)
        self.assertEqual(first.data.revision, 1)
        retry = owner.client.post(path, json=body, headers=headers)
        self.assertEqual(retry.status_code, 201)
        self.assertEqual(ApiReply[SceneView].model_validate(retry.json()).data, first.data)
        self.now += timedelta(seconds=1)
        patch = PatchScene(name="安静阅读", phrases=("请帮我找这本书",), expected_revision=1)
        target = f"/api/v1/scenes/{first.data.scene_id}"
        patch_headers = owner.headers()
        changed = owner.client.patch(
            target, json=patch.model_dump(mode="json", exclude_unset=True, by_alias=True), headers=patch_headers
        )
        self.assertEqual(changed.status_code, 200)
        second = ApiReply[SceneView].model_validate(changed.json()).data
        self.assertEqual(second.phrases, ("请帮我找这本书",))
        self.assertEqual(second.name, "安静阅读")
        self.assertEqual(second.revision, 2)
        self.assertEqual(second.created_at, first.data.created_at)
        self.assertEqual(second.updated_at, self.now)
        deletion = DeleteScene(expected_revision=2).model_dump(mode="json", by_alias=True)
        delete_headers = owner.headers()
        removed = owner.client.request("DELETE", target, json=deletion, headers=delete_headers)
        self.assertEqual(removed.status_code, 204)
        self.assertEqual(removed.content, b"")
        again = owner.client.request("DELETE", target, json=deletion, headers=delete_headers)
        self.assertEqual(again.status_code, 204)
        listed = owner.client.get(path)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()["data"]), 8)
        old_create = owner.client.post(path, json=body, headers=headers)
        self.assertEqual(old_create.status_code, 201)
        self.assertEqual(ApiReply[SceneView].model_validate(old_create.json()).data, first.data)
        self.assertEqual(len(owner.client.get(path).json()["data"]), 8)
        self.assertEqual(removed.headers["cache-control"], "no-store")
