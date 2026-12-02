from datetime import UTC, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from shenban.product.database import connect
from shenban.product.identity.models import IdentityResponse
from tests.product.child_workspace.support import WorkspaceCase
from tests.product.expression_sessions.support import ExpressionCase, path
from tests.product.support import ChildFixture


class ExpressionRecordsTests(WorkspaceCase, ExpressionCase):
    def setUp(self) -> None:
        super().setUp()
        self.now = self.now.astimezone(UTC).replace(hour=15, minute=58, second=0, microsecond=0)
        self.parent = self.registered_child()
        self.records_path = f"/api/v1/children/{self.parent.child.child_id}/expression-records"

    def save_expression(self, actor: ChildFixture, text: str) -> tuple[str, str]:
        scene = self.daily(actor)
        expression = self.created(actor, {"source": "text", "sceneId": str(scene.scene_id), "text": text})
        result = actor.client.post(
            f"/api/v1/expression-sessions/{expression.session_id}/confirm",
            json={"confirmedText": text, "expectedRevision": 1},
            headers=actor.headers(),
        )
        self.assertEqual(result.status_code, 200, result.text)
        return str(expression.session_id), str(result.json()["data"]["recordId"])

    def test_child_confirmation_is_visible_only_in_guardian_record_scope(self) -> None:
        device, original = self.other_device(self.parent.actor_id)
        activated = self.activate(device, self.parent.child.child_id, original.meta.csrf_token)
        self.assertEqual(activated.status_code, 200, activated.text)
        active_child = IdentityResponse.model_validate_json(device.get("/api/v1/me").content)
        actor = ChildFixture(device, active_child.data.user_id, active_child.meta.csrf_token, self.parent.child)
        expression, record = self.save_expression(actor, "我想休息一下。")
        self.assertIn(device.get(self.records_path).status_code, (403, 404))
        own_list = self.parent.client.get(self.records_path)
        self.assertEqual(own_list.status_code, 200, own_list.text)
        values = own_list.json()["data"]
        self.assertEqual(len(values), 1)
        self.assertEqual((values[0]["recordId"], values[0]["sessionId"]), (record, expression))
        self.assertEqual(values[0]["confirmedText"], "我想休息一下。")
        self.assertIsNone(values[0]["rawText"])
        self.assertIsNone(values[0]["durationMs"])
        item_path = f"/api/v1/expression-records/{record}"
        other = self.registered_child()
        self.assertIn(other.client.get(item_path).status_code, (403, 404))
        rejected = other.client.patch(
            item_path, json={"expectedRevision": 1, "category": "custom"}, headers=other.headers()
        )
        self.assertIn(rejected.status_code, (403, 404))
        self.assertIsNone(self.parent.client.get(item_path).json()["data"]["audioUrl"])

    def test_pagination_search_category_and_family_date_bind_cursor(self) -> None:
        old_time = self.now
        _, oldest = self.save_expression(self.parent, "稍后我想喝温水。")
        self.now += timedelta(minutes=4)
        _, training = self.save_expression(self.parent, "今天想练习。")
        _, newest = self.save_expression(self.parent, "谢谢你帮我倒水。")
        item_path = f"/api/v1/expression-records/{training}"
        patched = self.parent.client.patch(
            item_path, json={"expectedRevision": 1, "category": "training"}, headers=self.parent.headers()
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        first = self.parent.client.get(self.records_path, params={"limit": 1})
        self.assertEqual(first.status_code, 200, first.text)
        page = first.json()
        self.assertTrue(page["meta"]["hasMore"])
        cursor = page["meta"]["nextCursor"]
        second = self.parent.client.get(self.records_path, params={"cursor": cursor})
        self.assertEqual(second.status_code, 200, second.text)
        record_ids = [item["recordId"] for item in page["data"] + second.json()["data"]]
        self.assertEqual(record_ids, sorted([training, newest], reverse=True) + [oldest])
        self.assertEqual(
            self.parent.client.get(
                self.records_path,
                params={"q": "喝", "cursor": cursor},
            ).status_code,
            422,
        )
        found = self.parent.client.get(self.records_path, params={"q": " 温水 "}).json()["data"]
        self.assertEqual([item["recordId"] for item in found], [oldest])
        owned_date = old_time.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()
        date_result = self.parent.client.get(self.records_path, params={"start": owned_date, "end": owned_date})
        self.assertEqual(date_result.status_code, 200, date_result.text)
        self.assertEqual([item["recordId"] for item in date_result.json()["data"]], [oldest])
        categories = self.parent.client.get(self.records_path, params={"category": "training"}).json()["data"]
        self.assertEqual([item["recordId"] for item in categories], [training])

    def test_parent_revision_preserves_confirmed_session_and_replays_historical_receipt(self) -> None:
        expression, record = self.save_expression(self.parent, "您好。")
        url = f"/api/v1/expression-records/{record}"
        key = str(uuid4())
        submitted = {"expectedRevision": 1, "confirmedText": "您好，请帮我。", "category": "custom"}
        first = self.parent.client.patch(url, json=submitted, headers=self.parent.headers(key))
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["data"]["revision"], 2)
        stale = self.parent.client.patch(url, json=submitted, headers=self.parent.headers())
        self.assertEqual(stale.status_code, 409)
        forbidden = self.parent.client.patch(
            url, json={"expectedRevision": 2, "rawText": "不能覆盖"}, headers=self.parent.headers()
        )
        self.assertEqual(forbidden.status_code, 422)
        unchanged = self.parent.client.patch(
            url, json={"expectedRevision": 2, "category": "custom"}, headers=self.parent.headers()
        )
        self.assertEqual(unchanged.status_code, 200, unchanged.text)
        self.assertEqual(unchanged.json()["data"]["revision"], 2)
        second = self.parent.client.patch(
            url, json={"expectedRevision": 2, "category": "training"}, headers=self.parent.headers()
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["data"]["revision"], 3)
        echoed = self.parent.client.patch(url, json=submitted, headers=self.parent.headers(key))
        self.assertEqual(echoed.json()["data"], first.json()["data"])
        canonical = self.parent.client.get(f"{path(self.parent.child.child_id)}/{UUID(expression)}")
        self.assertEqual(canonical.json()["data"]["confirmedText"], "您好。")
        with connect(self.settings) as connection:
            history = connection.execute(
                "SELECT revision,confirmed_text,category FROM product_expression_record_versions "
                "WHERE record_id=? ORDER BY revision",
                (record,),
            ).fetchall()
        self.assertEqual(
            history,
            [
                (1, "您好。", "daily"),
                (2, "您好，请帮我。", "custom"),
                (3, "您好，请帮我。", "training"),
            ],
        )
