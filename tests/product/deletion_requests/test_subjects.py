from tests.product.expression_sessions.support import ExpressionCase

SUBJECTS = "/api/v1/deletion-requests/subjects"


class DeletionSubjectTests(ExpressionCase):
    def test_privacy_selection_includes_only_this_guardians_active_and_archived_children(self) -> None:
        owner = self.registered_child()
        sibling = self.another_child(owner)
        outsider = self.registered_child()
        child_id = owner.child.child_id
        saved = owner.client.post(
            f"/api/v1/children/{child_id}/archive",
            json={"reason": "测试资料入口与普通目录分开", "expectedRevision": owner.child.revision},
            headers=owner.headers(),
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        children = owner.client.get("/api/v1/children")
        self.assertEqual(children.status_code, 200, children.text)
        self.assertNotIn(child_id, [row["childId"] for row in children.json()["data"]])

        reply = owner.client.get(SUBJECTS)
        self.assertEqual(reply.status_code, 200, reply.text)
        data = reply.json()["data"]
        self.assertEqual(
            {row["childId"]: row["state"] for row in data},
            {child_id: "archived", sibling.child.child_id: "active"},
        )
        self.assertTrue(all(set(row) == {"childId", "nickname", "state"} for row in data))
        self.assertEqual(reply.headers["Cache-Control"], "no-store")
        foreign = outsider.client.get(SUBJECTS)
        self.assertEqual(foreign.status_code, 200, foreign.text)
        self.assertEqual([row["childId"] for row in foreign.json()["data"]], [outsider.child.child_id])
