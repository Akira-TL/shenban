from tests.product.support import ProductTestCase


class ExpressionCreationTests(ProductTestCase):
    def test_typed_input_creates_a_persistent_unconfirmed_session(self) -> None:
        owner = self.registered_child()
        base = f"/api/v1/children/{owner.child.child_id}"
        scenes = owner.client.get(f"{base}/scenes")
        self.assertEqual(scenes.status_code, 200)
        scene = next(item for item in scenes.json()["data"] if item["name"] == "日常交流")
        headers = owner.headers()
        sent = owner.client.post(
            f"{base}/expression-sessions",
            json={"source": "text", "sceneId": scene["sceneId"], "text": "  我想自己说：Cafe\u0301  "},
            headers=headers,
        )
        self.assertEqual(sent.status_code, 201)
        data = sent.json()["data"]
        self.assertEqual((data["sourceText"], data["editDraft"]), ("我想自己说：Café", "我想自己说：Café"))
        self.assertEqual((data["status"], data["revision"]), ("awaiting_confirmation", 1))
        self.assertEqual(
            (data["rawText"], data["candidates"], data["confirmedText"], data["confirmedRevision"]),
            (None, [], None, None),
        )
        self.assertEqual((data["recordingId"], data["phraseId"]), (None, None))
        self.assertEqual((data["childId"], data["createdBy"]), (owner.child.child_id, owner.actor_id))
        self.assertEqual(sent.json()["meta"]["operationId"], headers["Idempotency-Key"])
        self.assertEqual(sent.headers["cache-control"], "no-store")
        current = owner.client.get(f"{base}/expression-sessions/{data['sessionId']}")
        original = owner.client.get(f"{base}/expression-session-operations/{headers['Idempotency-Key']}")
        self.assertEqual((current.status_code, original.status_code), (200, 200))
        self.assertEqual(current.json()["data"], data)
        self.assertEqual(original.json()["data"]["result"], data)
