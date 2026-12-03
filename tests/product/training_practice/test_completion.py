from uuid import uuid4

from tests.product.training_practice.support import SESSIONS, PracticeCase


class IncompleteTrainingTests(PracticeCase):
    def test_skipping_required_practice_leaves_session_and_task_in_progress(self) -> None:
        course, (required, _) = self.course()
        task = self.assigned(course)
        child = self.child_actor(self.owner)
        opened = child.client.post(
            SESSIONS,
            json={
                "childId": child.child.child_id,
                "taskInstanceId": task,
                "contentVersionId": str(course.version_id),
            },
            headers=child.headers(),
        )
        self.assertEqual(opened.status_code, 201, opened.text)
        training = opened.json()["data"]["trainingSessionId"]
        base = f"{SESSIONS}/{training}"
        attempt = str(uuid4())
        skipped = child.client.post(
            base + "/attempts",
            json={"attemptId": attempt, "itemId": str(required.item_id), "action": "skip", "activeIntervals": []},
            headers=child.headers(attempt),
        )
        self.assertEqual(skipped.status_code, 202, skipped.text)
        current = child.client.get(base).json()["data"]
        operation = str(uuid4())
        incomplete = child.client.post(
            base + "/complete",
            json={
                "operationId": operation,
                "expectedRevision": current["revision"],
                "endedAt": self.now.isoformat().replace("+00:00", "Z"),
            },
            headers=child.headers(operation),
        )
        self.assertEqual(incomplete.status_code, 409, incomplete.text)
        self.assertEqual(incomplete.json()["error"]["code"], "TRAINING_INCOMPLETE")
        self.assertEqual(child.client.get(base + "/completion").status_code, 404)
        attempt_history = child.client.get(base + "/attempts").json()["data"]
        self.assertEqual(len(attempt_history), 1)
        self.assertEqual(attempt_history[0]["status"], "skipped")
        tasks = self.owner.client.get(f"/api/v1/children/{child.child.child_id}/task-instances")
        self.assertEqual(tasks.status_code, 200, tasks.text)
        actual = tasks.json()["data"][0]
        self.assertEqual(
            (actual["taskInstanceId"], actual["status"], actual["completionEventId"]), (task, "in_progress", None)
        )
        self.assertEqual(child.client.get(base).json()["data"], current)
