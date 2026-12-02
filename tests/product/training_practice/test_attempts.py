from datetime import timedelta
from uuid import uuid4

from tests.product.training_practice.support import SESSIONS, PracticeCase


class TrainingAttemptTests(PracticeCase):
    def test_invalid_recording_skip_and_replay_preserve_attempts_and_merge_time(self) -> None:
        course, (first, second) = self.course()
        child = self.child_actor(self.owner)
        started = child.client.post(
            SESSIONS,
            json={"childId": self.owner.child.child_id, "contentVersionId": str(course.version_id)},
            headers=child.headers(),
        )
        self.assertEqual(started.status_code, 201, started.text)
        session = started.json()["data"]
        self.assertIsNone(session["taskInstanceId"])
        path = f"{SESSIONS}/{session['trainingSessionId']}"
        attempts = f"{path}/attempts"
        self.now += timedelta(seconds=5)
        missing = {
            "attemptId": str(uuid4()),
            "itemId": str(first.item_id),
            "action": "record",
            "activeIntervals": [{"startMs": 0, "endMs": 1200}],
        }
        invalid = child.client.post(attempts, json=missing, headers=child.headers(str(missing["attemptId"])))
        self.assertEqual(invalid.status_code, 202, invalid.text)
        result = invalid.json()["data"]
        self.assertEqual((result["status"], result["reasons"], result["score"]), ("invalid", ["NO_RECORDING"], None))
        replay = child.client.post(attempts, json=missing, headers=child.headers(str(missing["attemptId"])))
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertEqual(replay.json()["data"], result)
        mismatch = child.client.post(
            attempts,
            json={**missing, "itemId": str(second.item_id)},
            headers=child.headers(str(missing["attemptId"])),
        )
        self.assertEqual(mismatch.status_code, 409, mismatch.text)

        skipped = {
            "attemptId": str(uuid4()),
            "itemId": str(second.item_id),
            "action": "skip",
            "activeIntervals": [{"startMs": 1000, "endMs": 1800}, {"startMs": 2200, "endMs": 3000}],
        }
        accepted = child.client.post(attempts, json=skipped, headers=child.headers(str(skipped["attemptId"])))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertEqual(accepted.json()["data"]["status"], "skipped")
        history = child.client.get(attempts)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual([entry["status"] for entry in history.json()["data"]], ["invalid", "skipped"])
        state = child.client.get(path).json()["data"]
        self.assertEqual(state["effectiveDurationMs"], 2600)
        self.assertEqual(state["activeIntervals"], [{"startMs": 0, "endMs": 1800}, {"startMs": 2200, "endMs": 3000}])
        self.assertEqual((state["status"], state["endedAt"]), ("active", None))
