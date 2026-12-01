from uuid import uuid4

from tests.product.scenes.support import SceneTestCase


class SceneValidationTests(SceneTestCase):
    def test_blank_lines_do_not_count_toward_the_number_of_phrases(self) -> None:
        owner = self.registered_child()
        scene = self.create_scene(owner, "散步", ("  ", " 我想出门 ", "我想休息", "\t", "我想回家", "", "请等我"))
        self.assertEqual(scene.phrases, ("我想出门", "我想休息", "我想回家", "请等我"))
        changed = owner.client.patch(
            self.target(scene.scene_id),
            json={"phrases": ["", "   ", "我想再走一会儿", ""], "expectedRevision": 1},
            headers=owner.headers(),
        )
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json()["data"]["phrases"], ["我想再走一会儿"])

    def test_nfc_whitespace_and_system_names_are_unique_per_child(self) -> None:
        owner = self.registered_child()
        scene = self.create_scene(owner, " Cafe\u0301 ", (" e\u0301 ",))
        self.assertEqual(scene.name, "Café")
        self.assertEqual(scene.phrases, ("é",))
        duplicate = owner.client.post(
            self.scene_path(owner), json={"name": "Café", "phrases": ["另外的短语"]}, headers=owner.headers()
        )
        self.assertEqual(duplicate.status_code, 409)
        system = owner.client.post(
            self.scene_path(owner), json={"name": " 日常交流 ", "phrases": ["不得覆盖系统"]}, headers=owner.headers()
        )
        self.assertEqual(system.status_code, 409)
        other = self.create_scene(owner, "另一个名称")
        conflict = owner.client.patch(
            self.target(other.scene_id), json={"name": "Cafe\u0301", "expectedRevision": 1}, headers=owner.headers()
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(self.custom_scenes(owner), tuple(sorted((scene, other), key=lambda item: str(item.scene_id))))

    def test_lengths_count_normalized_unicode_codepoints_and_phrases_one_to_four(self) -> None:
        owner = self.registered_child()
        maximum = self.create_scene(owner, "😀" * 12, ("😀" * 30, "第二句", "第三句", "第四句"))
        self.assertEqual(len(maximum.name), 12)
        self.assertEqual(len(maximum.phrases[0]), 30)
        for name, phrases in (
            ("😀" * 13, ["有效短语"]),
            (" ", ["有效短语"]),
            ("长度短语", []),
            ("长度短语", ["一", "二", "三", "四", "五"]),
            ("长度短语", ["\t "]),
            ("长度短语", ["😀" * 31]),
            ("长度短语", [True]),
        ):
            with self.subTest(name=name, phrases=phrases):
                invalid = owner.client.post(
                    self.scene_path(owner), json={"name": name, "phrases": phrases}, headers=owner.headers()
                )
                self.assertEqual(invalid.status_code, 422)
        composed = self.create_scene(owner, "e\u0301" * 12, ("e\u0301" * 30,))
        self.assertEqual(composed.name, "é" * 12)
        self.assertEqual(composed.phrases, ("é" * 30,))
        self.assertEqual(len(self.custom_scenes(owner)), 2)

    def test_system_scenes_are_immutable_and_scene_origin_cannot_be_chosen_by_clients(self) -> None:
        owner = self.registered_child()
        system = owner.client.get("/api/v1/scenes/system").json()["data"]
        target = f"/api/v1/scenes/{system[0]['sceneId']}"
        self.assertEqual(
            owner.client.patch(
                target, json={"name": "不能改名", "expectedRevision": 1}, headers=owner.headers()
            ).status_code,
            403,
        )
        self.assertEqual(
            owner.client.request("DELETE", target, json={"expectedRevision": 1}, headers=owner.headers()).status_code,
            403,
        )
        invalid = owner.client.post(
            self.scene_path(owner),
            json={
                "name": "伪装来源",
                "phrases": ["请帮我"],
                "source": "system",
                "childId": str(uuid4()),
                "dataOrigin": "real",
            },
            headers=owner.headers(),
        )
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(owner.client.get("/api/v1/scenes/system").json()["data"], system)
        self.assertEqual(self.custom_scenes(owner), ())

    def test_empty_patch_null_values_and_non_integer_revisions_are_rejected(self) -> None:
        owner = self.registered_child()
        scene = self.create_scene(owner)
        for body in (
            {"expectedRevision": 1},
            {"name": None, "expectedRevision": 1},
            {"phrases": None, "expectedRevision": 1},
            {"name": "不能变", "expectedRevision": True},
            {"name": "不能变", "expectedRevision": "1"},
            {"name": "不能变", "expectedRevision": 0},
        ):
            with self.subTest(body=body):
                response = owner.client.patch(self.target(scene.scene_id), json=body, headers=owner.headers())
                self.assertEqual(response.status_code, 422)
        for revision in (True, "1", 0):
            response = owner.client.request(
                "DELETE", self.target(scene.scene_id), json={"expectedRevision": revision}, headers=owner.headers()
            )
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.custom_scenes(owner), (scene,))

    def test_write_requires_csrf_origin_and_uuid_idempotency_key(self) -> None:
        owner = self.registered_child()
        body = {"name": "不会保存", "phrases": ["没有有效写请求"]}
        cases = (
            {"Idempotency-Key": str(uuid4())},
            {"X-CSRF-Token": owner.csrf, "Idempotency-Key": str(uuid4()), "Origin": "https://foreign.invalid"},
            {"X-CSRF-Token": owner.csrf},
            {"X-CSRF-Token": owner.csrf, "Idempotency-Key": "invalid-key"},
        )
        for headers, expected in zip(cases, (403, 403, 422, 422), strict=True):
            with self.subTest(expected=expected, headers=tuple(headers)):
                response = owner.client.post(self.scene_path(owner), json=body, headers=headers)
                self.assertEqual(response.status_code, expected)
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.custom_scenes(owner), ())
