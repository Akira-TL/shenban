from datetime import UTC, datetime
from uuid import UUID, uuid4

from tests.product.plans.support import PlanCase, PlanRouteCase


class PlanContextTests(PlanRouteCase):
    def test_empty_list_has_the_current_child_and_family_local_date(self) -> None:
        self.now = datetime(2026, 12, 1, 17, tzinfo=UTC)
        owner = self.registered_child()
        response = owner.client.get(f"/api/v1/children/{owner.child.child_id}/plans")

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["data"], [])
        self.assertEqual(
            body["meta"]["context"],
            {
                "childId": owner.child.child_id,
                "nickname": owner.child.nickname,
                "timezone": "Asia/Shanghai",
                "today": "2026-12-02",
                "canEdit": True,
                "source": "guardian",
            },
        )
        self.assertFalse(body["meta"]["hasMore"])
        self.assertIsNone(body["meta"]["nextCursor"])


class PlanDraftTests(PlanCase):
    def test_create_assigns_stable_task_ids_and_resolves_the_published_completion_rule(self) -> None:
        book = self.training_book(91)
        self.publish(book)
        first_task = self.task(book, name="  Cafe\u0301  ")
        second_task = self.task(book, name="复述故事", minutes=12)
        second_task["weekdayMask"] = 64
        second_task["days"] = 1
        body = self.plan_body(first_task, second_task)
        headers = self.owner.headers(str(uuid4()))
        response = self.owner.client.post(self.child_plans, json=body, headers=headers)

        self.assertEqual(response.status_code, 201, response.text)
        reply = response.json()
        draft = reply["data"]
        self.assertEqual(set(reply), {"data", "meta"})
        self.assertEqual((reply["meta"]["operationId"], reply["meta"]["revision"]), (headers["Idempotency-Key"], 1))
        self.assertEqual(response.headers["X-Request-ID"], reply["meta"]["requestId"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(
            set(draft),
            {
                "planId",
                "planVersionId",
                "childId",
                "version",
                "revision",
                "authorId",
                "source",
                "derivedFrom",
                "goal",
                "startDate",
                "endDate",
                "timezone",
                "tasks",
                "status",
                "weeklyMinutes",
            },
        )
        self.assertEqual(
            (draft["childId"], draft["version"], draft["revision"], draft["status"], draft["weeklyMinutes"]),
            (self.owner.child.child_id, 0, 1, "draft", 27),
        )
        self.assertEqual(
            (draft["authorId"], draft["source"], draft["derivedFrom"]), (self.owner.actor_id, "guardian", None)
        )
        self.assertNotEqual(UUID(draft["planId"]), UUID(draft["planVersionId"]))
        first, second = draft["tasks"]
        self.assertNotEqual(UUID(first["planTaskId"]), UUID(second["planTaskId"]))
        assert book.completion_policy is not None
        self.assertEqual(
            (first["name"], first["weekdayMask"], first["days"], first["completionPolicyId"]),
            ("Café", 21, 3, str(book.completion_policy.completion_policy_id)),
        )
        replay = self.owner.client.post(self.child_plans, json=body, headers=headers)
        self.assertEqual((replay.status_code, replay.json()["data"]), (201, draft))
        self.assertEqual(replay.json()["meta"]["operationId"], headers["Idempotency-Key"])
        self.assertEqual(replay.json()["meta"]["revision"], 1)
        with self.client() as reopened:
            reopened.cookies.update(self.owner.client.cookies)
            listing = reopened.get(self.child_plans, params={"status": "draft"})
        self.assertEqual((listing.status_code, listing.json()["data"]), (200, [draft]))

    def test_replacement_preserves_task_identity_and_replays_the_original_revision(self) -> None:
        book = self.training_book(92)
        self.publish(book)
        client = self.owner.client
        body = self.plan_body(self.task(book), self.task(book, name="待移除"))
        create_headers = self.owner.headers()
        created = client.post(self.child_plans, json=body, headers=create_headers)
        self.assertEqual(created.status_code, 201, created.text)
        first = created.json()["data"]
        path = f"/api/v1/plans/{first['planId']}/draft"
        kept = self.task(book, name="调整问候", minutes=6)
        kept["planTaskId"] = first["tasks"][0]["planTaskId"]
        kept["completionPolicyId"] = first["tasks"][0]["completionPolicyId"]
        changed = self.replacement(1, kept)
        save_headers = self.owner.headers()
        replaced = client.put(path, json=changed, headers=save_headers)

        self.assertEqual(replaced.status_code, 200, replaced.text)
        reply = replaced.json()
        second = reply["data"]
        self.assertEqual(
            (reply["meta"]["operationId"], reply["meta"]["revision"]), (save_headers["Idempotency-Key"], 2)
        )
        self.assertEqual(replaced.headers["X-Request-ID"], reply["meta"]["requestId"])
        self.assertEqual(replaced.headers["Cache-Control"], "no-store")
        self.assertEqual(
            (second["planId"], second["planVersionId"], second["version"], second["revision"], second["weeklyMinutes"]),
            (first["planId"], first["planVersionId"], 0, 2, 18),
        )
        self.assertEqual(second["tasks"], [kept])
        later = client.put(path, json=self.replacement(2, goal="保留空草稿"), headers=self.owner.headers())
        self.assertEqual(later.status_code, 200, later.text)
        third = later.json()["data"]
        self.assertEqual((third["revision"], third["tasks"], third["weeklyMinutes"]), (3, [], 0))
        self.assertEqual(client.post(self.child_plans, json=body, headers=create_headers).json()["data"], first)
        replay = client.put(path, json=changed, headers=save_headers).json()
        self.assertEqual(replay["data"], second)
        self.assertEqual(
            (replay["meta"]["operationId"], replay["meta"]["revision"]), (save_headers["Idempotency-Key"], 2)
        )

        mismatch = client.put(path, json=self.replacement(1), headers=save_headers)
        self.assertEqual((mismatch.status_code, mismatch.json()["error"]["code"]), (409, "IDEMPOTENCY_MISMATCH"))
        stale = client.put(path, json=changed, headers=self.owner.headers())
        self.assertEqual(
            (stale.status_code, stale.json()["error"]["code"], stale.json()["error"]["currentRevision"]),
            (409, "REVISION_CONFLICT", 3),
        )
        self.assertEqual(client.get(self.child_plans).json()["data"], [third])
