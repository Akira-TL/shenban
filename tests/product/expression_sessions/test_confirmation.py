from hashlib import sha256
from uuid import UUID, uuid4

from httpx import Response

from shenban.product.database import connect
from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.responses import ApiReply
from tests.product.expression_sessions.support import ExpressionBody, ExpressionCase, path
from tests.product.support import ChildFixture


class ConfirmationTests(ExpressionCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.registered_child()
        self.scene = self.daily(self.owner)

    def confirm(
        self,
        session: UUID,
        text: str,
        revision: int,
        *,
        key: str | None = None,
        actor: ChildFixture | None = None,
        candidate: str | None = None,
    ) -> Response:
        actor = actor or self.owner
        response: Response = actor.client.post(
            f"/api/v1/expression-sessions/{session}/confirm",
            json={
                "confirmedText": text,
                "expectedRevision": revision,
                **({"selectedCandidateId": candidate} if candidate is not None else {}),
            },
            headers=actor.headers(key),
        )
        return response

    def expression(self, identifier: UUID) -> ExpressionSession:
        response = self.owner.client.get(f"{path(self.owner.child.child_id)}/{identifier}")
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[ExpressionSession].model_validate_json(response.content).data

    def test_phrase_creates_one_record_with_immutable_confirmation_and_reuses_original_receipt(self) -> None:
        submitted = self.created(
            self.owner,
            ExpressionBody(source="phrase", sceneId=str(self.scene.scene_id), text=self.scene.phrases[0]),
        )
        key = str(uuid4())
        first = self.confirm(submitted.session_id, " 我想喝温水。 ", 1, key=key)
        self.assertEqual(first.status_code, 200, first.text)
        receipt = first.json()["data"]
        self.assertEqual(receipt["confirmedRevision"], 2)
        self.assertEqual(receipt["textHash"], sha256("我想喝温水。".encode()).hexdigest())
        altered = self.confirm(submitted.session_id, "请帮帮我。", 1, key=key)
        self.assertEqual(altered.status_code, 409)
        self.assertEqual(self.confirm(submitted.session_id, "我想再喝一点。", 1).status_code, 409)
        revised = self.confirm(submitted.session_id, "我想再喝一点。", 2)
        self.assertEqual(revised.status_code, 200, revised.text)
        self.assertEqual(revised.json()["data"]["recordId"], receipt["recordId"])
        self.assertEqual(revised.json()["data"]["confirmedRevision"], 3)
        self.assertEqual(self.confirm(submitted.session_id, "我想喝温水。", 1, key=key).json()["data"], receipt)
        view = self.expression(submitted.session_id)
        self.assertEqual(
            (view.status, view.source_text, view.confirmed_text),
            (
                "confirmed",
                self.scene.phrases[0],
                "我想再喝一点。",
            ),
        )
        self.assertIsNone(view.raw_text)
        with connect(self.settings) as connection:
            versions = connection.execute(
                "SELECT confirmed_revision,confirmed_text FROM product_expression_record_versions "
                "WHERE record_id=? ORDER BY revision",
                (receipt["recordId"],),
            ).fetchall()
        self.assertEqual(versions, [(2, "我想喝温水。"), (3, "我想再喝一点。")])

    def test_blank_long_and_unrelated_candidate_cannot_confirm_typed_expression(self) -> None:
        submitted = self.created(
            self.owner,
            ExpressionBody(source="text", sceneId=str(self.scene.scene_id), text="我想休息"),
        )
        for text in (" \n ", "字" * 501):
            self.assertEqual(self.confirm(submitted.session_id, text, 1).status_code, 422)
        valid = "请帮帮我"
        self.assertEqual(
            self.confirm(submitted.session_id, valid, 1, candidate=str(uuid4())).status_code,
            422,
        )
        other = self.registered_child()
        self.assertIn(self.confirm(submitted.session_id, valid, 1, actor=other).status_code, (403, 404))
        self.assertEqual(self.expression(submitted.session_id), submitted)
        accepted = self.confirm(submitted.session_id, "  e\u0301  ", 1)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(self.expression(submitted.session_id).confirmed_text, "é")

    def test_confirmation_write_failure_rolls_back_record_and_retry_uses_original_key(self) -> None:
        submitted = self.created(
            self.owner,
            ExpressionBody(source="text", sceneId=str(self.scene.scene_id), text="请等一下"),
        )
        key = str(uuid4())
        with connect(self.settings) as connection:
            connection.executescript(
                "CREATE TRIGGER test_confirmation_audit_failure BEFORE INSERT ON product_audit_events "
                "WHEN NEW.action='expression_session.confirmed' BEGIN SELECT RAISE(ABORT, 'controlled'); END;"
            )
        self.assertEqual(self.confirm(submitted.session_id, "请等一下", 1, key=key).status_code, 503)
        self.assertEqual(self.expression(submitted.session_id), submitted)
        with connect(self.settings) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM product_expression_records").fetchone(), (0,))
            connection.execute("DROP TRIGGER test_confirmation_audit_failure")
        resumed = self.confirm(submitted.session_id, "请等一下", 1, key=key)
        self.assertEqual(resumed.status_code, 200, resumed.text)
