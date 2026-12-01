from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from httpx import Response

from shenban.product.responses import ApiReply
from shenban.product.scenes.models import SceneView
from tests.product.scenes.support import SceneTestCase


class SceneOperationTests(SceneTestCase):
    def test_revision_conflict_preserves_both_the_scene_and_other_scenes(self) -> None:
        owner = self.registered_child()
        first, untouched = self.create_scene(owner, "第一场景"), self.create_scene(owner, "另一场景")
        target = self.target(first.scene_id)
        changed = owner.client.patch(
            target, json={"name": "已保存名称", "expectedRevision": 1}, headers=owner.headers()
        )
        self.assertEqual(changed.status_code, 200)
        saved = ApiReply[SceneView].model_validate(changed.json()).data
        self.assertEqual(saved.phrases, ("请帮我找书",))
        conflict = owner.client.patch(
            target, json={"phrases": ["过期草稿"], "expectedRevision": 1}, headers=owner.headers()
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"]["currentRevision"], 2)
        rejected = owner.client.request("DELETE", target, json={"expectedRevision": 1}, headers=owner.headers())
        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(
            self.custom_scenes(owner), tuple(sorted((saved, untouched), key=lambda item: str(item.scene_id)))
        )

    def test_same_key_rejects_different_payload_action_and_target_and_returns_original_patch(self) -> None:
        owner = self.registered_child()
        first, second = self.create_scene(owner, "第一场景"), self.create_scene(owner, "第二场景")
        key = str(uuid4())
        body = {"phrases": ["原先保存的短语"], "expectedRevision": 1}
        response = owner.client.patch(self.target(first.scene_id), json=body, headers=owner.headers(key))
        self.assertEqual(response.status_code, 200)
        original = ApiReply[SceneView].model_validate(response.json()).data
        for target, changed in ((first, {"phrases": ["另一个内容"], "expectedRevision": 1}), (second, body)):
            rejected = owner.client.patch(self.target(target.scene_id), json=changed, headers=owner.headers(key))
            self.assertEqual(rejected.status_code, 409)
        rejected_action = owner.client.request(
            "DELETE", self.target(first.scene_id), json={"expectedRevision": 2}, headers=owner.headers(key)
        )
        self.assertEqual(rejected_action.status_code, 409)
        later = owner.client.patch(
            self.target(first.scene_id), json={"name": "后续合法名称", "expectedRevision": 2}, headers=owner.headers()
        )
        self.assertEqual(later.status_code, 200)
        retry = owner.client.patch(self.target(first.scene_id), json=body, headers=owner.headers(key))
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(ApiReply[SceneView].model_validate(retry.json()).data, original)
        current = next(item for item in self.custom_scenes(owner) if item.scene_id == first.scene_id)
        self.assertEqual(current.name, "后续合法名称")
        self.assertEqual(current.revision, 3)
        self.assertEqual(next(item for item in self.custom_scenes(owner) if item.scene_id == second.scene_id), second)

    def test_two_simultaneous_creates_with_one_key_have_one_persistent_result(self) -> None:
        owner = self.registered_child()
        barrier = Barrier(2)
        key = str(uuid4())

        def send() -> Response:
            barrier.wait(timeout=10)
            result: Response = owner.client.post(
                self.scene_path(owner), json={"name": "并发创建", "phrases": ["只保存一次"]}, headers=owner.headers(key)
            )
            return result

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(send), workers.submit(send)]
            responses = [future.result(timeout=30) for future in futures]
        self.assertEqual([item.status_code for item in responses], [201, 201])
        first, second = (ApiReply[SceneView].model_validate(item.json()).data for item in responses)
        self.assertEqual(first, second)
        self.assertEqual(self.custom_scenes(owner), (first,))

    def test_two_simultaneous_updates_of_one_revision_have_one_winner(self) -> None:
        owner = self.registered_child()
        scene = self.create_scene(owner)
        barrier = Barrier(2)

        def send(name: str) -> Response:
            barrier.wait(timeout=10)
            result: Response = owner.client.patch(
                self.target(scene.scene_id), json={"name": name, "expectedRevision": 1}, headers=owner.headers()
            )
            return result

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(send, "并发名称一"), workers.submit(send, "并发名称二")]
            responses = [future.result(timeout=30) for future in futures]
        self.assertEqual(sorted(item.status_code for item in responses), [200, 409])
        winner = (
            ApiReply[SceneView].model_validate(next(item for item in responses if item.status_code == 200).json()).data
        )
        self.assertEqual(winner.revision, 2)
        self.assertEqual(self.custom_scenes(owner), (winner,))

    def test_deleted_name_can_be_reused_without_reviving_old_receipts(self) -> None:
        owner = self.registered_child()
        old = self.create_scene(owner, "可重用名称")
        key = str(uuid4())
        target = self.target(old.scene_id)
        deleted = owner.client.request("DELETE", target, json={"expectedRevision": 1}, headers=owner.headers(key))
        self.assertEqual(deleted.status_code, 204)
        replacement = self.create_scene(owner, "可重用名称", ("这是新场景",))
        self.assertNotEqual(replacement.scene_id, old.scene_id)
        repeated = owner.client.request("DELETE", target, json={"expectedRevision": 1}, headers=owner.headers(key))
        self.assertEqual(repeated.status_code, 204)
        new_key = owner.client.request("DELETE", target, json={"expectedRevision": 1}, headers=owner.headers())
        self.assertEqual(new_key.status_code, 404)
        self.assertEqual(self.custom_scenes(owner), (replacement,))
