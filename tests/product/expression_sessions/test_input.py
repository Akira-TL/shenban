from typing import TypedDict
from uuid import uuid4

from tests.product.expression_sessions.support import ExpressionBody, ExpressionCase, operation, path


class InvalidFields(TypedDict, total=False):
    source: str
    text: str | int
    phraseId: str | None
    recordingId: str
    rawText: str
    confirmedText: str
    candidates: list[str]


class ExpressionInputTests(ExpressionCase):
    def test_source_fields_are_mutually_exclusive_and_cannot_supply_results(self) -> None:
        owner = self.registered_child()
        scene_id = str(self.daily(owner).scene_id)
        key = str(uuid4())
        invalid: tuple[InvalidFields, ...] = (
            {"source": "text"},
            {"source": "phrase"},
            {"source": "audio"},
            {"source": "typing", "text": "原输入"},
            {"source": "text", "text": "文字", "recordingId": str(uuid4())},
            {"source": "text", "text": "文字", "phraseId": None},
            {"source": "phrase", "text": "我想喝水", "phraseId": str(uuid4())},
            {"source": "phrase", "text": "我想喝水", "phraseId": None},
            {"source": "phrase", "phraseId": None},
            {"source": "audio", "recordingId": str(uuid4()), "text": ""},
            {"source": "audio", "recordingId": str(uuid4()), "rawText": "识别成功"},
            {"source": "text", "text": "原输入", "confirmedText": "已经确认"},
            {"source": "text", "text": "原输入", "candidates": ["猜测"]},
            {"source": "text", "text": "  "},
            {"source": "text", "text": "😀" * 501},
            {"source": "text", "text": 42},
            {"source": "phrase", "text": "字" * 31},
        )
        for index, fields in enumerate(invalid):
            with self.subTest(index=index):
                rejected = owner.client.post(
                    path(owner.child.child_id), json={"sceneId": scene_id, **fields}, headers=owner.headers(key)
                )
                self.assertEqual(rejected.status_code, 422)
        omitted = owner.client.post(
            path(owner.child.child_id), json={"source": "text", "text": "没有场景"}, headers=owner.headers(key)
        )
        self.assertEqual(omitted.status_code, 422)
        self.assertEqual(owner.client.get(operation(owner.child.child_id, key)).status_code, 404)
        accepted = self.created(owner, ExpressionBody(source="text", sceneId=scene_id, text="e\u0301" * 500), key)
        self.assertEqual(accepted.source_text, "é" * 500)

    def test_create_requires_cookie_csrf_and_an_idempotency_key(self) -> None:
        owner = self.registered_child()
        body = ExpressionBody(source="text", sceneId=str(self.daily(owner).scene_id), text="写给自己的文字")
        child_path = path(owner.child.child_id)
        with self.client() as guest:
            self.assertEqual(guest.post(child_path, json=body, headers=owner.headers()).status_code, 401)
        self.assertEqual(
            owner.client.post(child_path, json=body, headers={"Idempotency-Key": str(uuid4())}).status_code, 403
        )
        self.assertEqual(
            owner.client.post(child_path, json=body, headers={"X-CSRF-Token": owner.csrf}).status_code, 422
        )
        forged = owner.client.post(
            child_path, json=body, headers={**owner.headers(), "Origin": "https://foreign.invalid"}
        )
        self.assertEqual(forged.status_code, 403)
