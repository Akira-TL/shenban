from uuid import UUID, uuid4

from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.responses import ApiReply
from tests.product.expression_sessions.support import ExpressionBody, ExpressionCase, operation, path


class ExpressionPhraseTests(ExpressionCase):
    def test_choice_ids_follow_scene_and_text_across_reordering_and_renaming(self) -> None:
        owner = self.registered_child()
        a = self.create_scene(owner, "操场", ("我想休息", "我想喝水", "我想休息"))
        b = self.create_scene(owner, "教室", ("我想休息",))
        start = self.choices(owner, a.scene_id)
        self.assertEqual(
            (start.child_id, start.scene_id, start.scene_revision), (UUID(owner.child.child_id), a.scene_id, 1)
        )
        self.assertEqual(tuple(item.text for item in start.phrases), ("我想休息", "我想喝水"))
        self.assertNotEqual(start.phrases[0].phrase_id, self.choices(owner, b.scene_id).phrases[0].phrase_id)
        patch = owner.client.patch(
            self.target(a.scene_id),
            json={"name": "运动场", "phrases": ["我想喝水", "我想休息"], "expectedRevision": 1},
            headers=owner.headers(),
        )
        self.assertEqual(patch.status_code, 200)
        reordered = self.choices(owner, a.scene_id)
        self.assertEqual(reordered.scene_revision, 2)
        self.assertEqual(reordered.phrases, start.phrases[::-1])
        rejected = self.post(
            owner, ExpressionBody(source="phrase", sceneId=str(b.scene_id), phraseId=str(start.phrases[0].phrase_id))
        )
        self.assertEqual(rejected.status_code, 409)
        matched = self.created(owner, ExpressionBody(source="phrase", sceneId=str(a.scene_id), text="我想休息"))
        self.assertEqual(matched.phrase_id, start.phrases[0].phrase_id)
        self.assertEqual(
            (matched.source_text, matched.edit_draft, matched.scene_snapshot.name), ("我想休息", "我想休息", "运动场")
        )
        for not_selected in (" 我想休息", "我想找老师"):
            self.assertEqual(
                self.post(
                    owner, ExpressionBody(source="phrase", sceneId=str(a.scene_id), text=not_selected)
                ).status_code,
                409,
            )

    def test_removed_choice_cannot_start_a_session_but_recovery_keeps_original_snapshot(self) -> None:
        owner = self.registered_child()
        scene = self.create_scene(owner, "画室", ("请给我蓝色", "我想画树"))
        chosen = self.choices(owner, scene.scene_id).phrases[0]
        body = ExpressionBody(source="phrase", sceneId=str(scene.scene_id), phraseId=str(chosen.phrase_id))
        key = str(uuid4())
        first = self.created(owner, body, key)
        self.assertEqual((first.source, first.source_text, first.phrase_id), ("phrase", "请给我蓝色", chosen.phrase_id))
        self.assertEqual(
            (first.status, first.raw_text, first.candidates, first.confirmed_text, first.confirmed_revision),
            ("awaiting_confirmation", None, (), None, None),
        )
        self.assertEqual(first.scene_snapshot.revision, 1)
        self.assertEqual(first.scene_snapshot.phrases, ("请给我蓝色", "我想画树"))
        changed = owner.client.patch(
            self.target(scene.scene_id),
            json={"name": "新画室", "phrases": ["请给我黄色"], "expectedRevision": 1},
            headers=owner.headers(),
        )
        self.assertEqual(changed.status_code, 200)
        stale_key = str(uuid4())
        rejected = self.post(owner, body, stale_key)
        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(rejected.json()["error"]["currentRevision"], 2)
        self.assertEqual(owner.client.get(operation(owner.child.child_id, stale_key)).status_code, 404)
        removed = owner.client.request(
            "DELETE", self.target(scene.scene_id), json={"expectedRevision": 2}, headers=owner.headers()
        )
        self.assertEqual(removed.status_code, 204)
        self.assertEqual(self.post(owner, body).status_code, 404)
        self.assertEqual(self.created(owner, body, key), first)
        current = owner.client.get(f"{path(owner.child.child_id)}/{first.session_id}")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(ApiReply[ExpressionSession].model_validate_json(current.content).data, first)
