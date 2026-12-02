from uuid import uuid4

from tests.product.training_practice.support import PracticeCase

SESSIONS = "/api/v1/training-sessions"


class TrainingSessionTests(PracticeCase):
    def test_start_pins_assigned_content_and_resumes_same_open_session(self) -> None:
        course, _ = self.course()
        instance = self.assigned(course)
        child_id = self.owner.child.child_id
        command = {"childId": child_id, "taskInstanceId": instance, "contentVersionId": str(course.version_id)}
        guardian = self.owner.client.post(SESSIONS, json=command, headers=self.owner.headers())
        self.assertEqual(guardian.status_code, 403, guardian.text)
        child = self.child_actor(self.owner)
        wrong = child.client.post(SESSIONS, json={**command, "contentVersionId": str(uuid4())}, headers=child.headers())
        self.assertEqual(wrong.status_code, 409, wrong.text)
        key = str(uuid4())
        created = child.client.post(SESSIONS, json=command, headers=child.headers(key))
        self.assertEqual(created.status_code, 201, created.text)
        session = created.json()["data"]
        self.assertEqual(
            (session["childId"], session["taskInstanceId"], session["status"], session["effectiveDurationMs"]),
            (child_id, instance, "active", 0),
        )
        path = f"{SESSIONS}/{session['trainingSessionId']}"
        for attempt_key in (key, str(uuid4())):
            resumed = child.client.post(SESSIONS, json=command, headers=child.headers(attempt_key))
            self.assertEqual(resumed.status_code, 201, resumed.text)
            self.assertEqual(resumed.json()["data"], session)
        self.assertEqual(child.client.get(path).json()["data"], session)
        shown = child.client.get(f"/api/v1/children/{child_id}/task-instances")
        self.assertEqual(shown.status_code, 200, shown.text)
        task = shown.json()["data"][0]
        self.assertEqual(
            (task["taskInstanceId"], task["status"], task["completionEventId"]), (instance, "in_progress", None)
        )
        other = self.child_actor(self.registered_child())
        self.assertEqual(other.client.get(path).status_code, 403)
