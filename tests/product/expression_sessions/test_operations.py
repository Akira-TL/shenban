from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from httpx import Response

from shenban.product.database import connect
from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.responses import ApiReply
from tests.product.expression_sessions.support import ExpressionBody, ExpressionCase, operation


class ExpressionOperationTests(ExpressionCase):
    def test_concurrent_posts_commit_one_session_and_one_minimal_audit_event(self) -> None:
        owner = self.registered_child()
        scene = self.daily(owner)
        text = "只应在我的表达会话内出现的文字"
        body = ExpressionBody(source="text", sceneId=str(scene.scene_id), text=text)
        key = str(uuid4())
        ready = Barrier(2)

        def send() -> Response:
            ready.wait(timeout=10)
            return self.post(owner, body, key)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = (pool.submit(send), pool.submit(send))
            replies = tuple(future.result(timeout=30) for future in futures)
        self.assertEqual(tuple(item.status_code for item in replies), (201, 201))
        a, b = (ApiReply[ExpressionSession].model_validate_json(item.content) for item in replies)
        self.assertEqual(a.data, b.data)
        self.assertEqual((a.meta.operation_id, b.meta.operation_id), (key, key))
        with connect(self.settings) as conn:
            events = conn.execute(
                "SELECT request_id,diff FROM product_audit_events WHERE actor_id=? AND child_id=? "
                "AND resource_id=? AND action='expression_session.created'",
                (owner.actor_id, owner.child.child_id, str(a.data.session_id)),
            ).fetchall()
        self.assertEqual(len(events), 1)
        self.assertIn(str(events[0][0]), (a.meta.request_id, b.meta.request_id))
        self.assertNotIn(text, str(events[0][1]))
        sibling = self.another_child(owner)
        self.assertEqual(self.post(sibling, body, key).status_code, 409)
        self.assertEqual(owner.client.get(operation(sibling.child.child_id, key)).status_code, 404)
        changed = ExpressionBody(source="text", sceneId=str(scene.scene_id), text="不同表达")
        self.assertEqual(self.post(owner, changed, key).status_code, 409)
        self.assertEqual(self.created(owner, body, key), a.data)

    def test_failed_audit_rolls_back_version_and_key_and_allows_the_same_retry(self) -> None:
        owner = self.registered_child()
        body = ExpressionBody(source="text", sceneId=str(self.daily(owner).scene_id), text="稍后再提交")
        key = str(uuid4())
        with connect(self.settings) as conn:
            conn.executescript(
                "CREATE TRIGGER fail_test_expression_audit BEFORE INSERT ON product_audit_events "
                "WHEN NEW.action='expression_session.created' BEGIN SELECT RAISE(ABORT,'test failure'); END;"
            )
        self.assertEqual(self.post(owner, body, key).status_code, 503)
        self.assertEqual(owner.client.get(operation(owner.child.child_id, key)).status_code, 404)
        with connect(self.settings) as conn:
            conn.execute("DROP TRIGGER fail_test_expression_audit")
        first = self.created(owner, body, key)
        self.assertEqual(
            owner.client.get(operation(owner.child.child_id, key)).json()["data"]["result"]["sessionId"],
            str(first.session_id),
        )
