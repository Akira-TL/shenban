from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from shenban.product.identity import issue_credential
from shenban.product.identity.models import IdentityResponse
from tests.product.training_practice.support import SESSIONS
from tests.product.training_practice.test_completion_recording import RecordedCompletionCase


class CompletedTrainingTrendsTests(RecordedCompletionCase):
    def test_zero_baseline_yields_points_without_growth_and_duration_keeps_gaps(self) -> None:
        self.now = self.now.replace(hour=15, minute=59, second=35)
        temporary = issue_credential(self.settings, self.owner.actor_id, clock=lambda: self.now)
        signed = self.owner.client.post("/api/v1/session/login", json={"credential": temporary.credential})
        self.assertEqual(signed.status_code, 200, signed.text)
        identity = IdentityResponse.model_validate_json(signed.content)
        self.owner = replace(self.owner, csrf=identity.meta.csrf_token)
        course, (required, _) = self.course(evidence="processed_recording", optional_second=True)
        old_task = self.assigned(course)
        child_id = self.owner.child.child_id
        tasks_path = f"/api/v1/children/{child_id}/task-instances"

        self.now += timedelta(seconds=35)
        ready = self.owner.client.get(tasks_path)
        self.assertEqual(ready.status_code, 200, ready.text)
        today_task = ready.json()["data"][0]["taskInstanceId"]
        self.assertNotEqual(old_task, today_task)
        child, training = self.begin(course, today_task)
        self.recorded_attempt(child, training, required.item_id)
        operation = str(uuid4())
        completed = child.client.post(
            f"{SESSIONS}/{training.training_session_id}/complete",
            json={
                "operationId": operation,
                "expectedRevision": 2,
                "endedAt": self.now.isoformat().replace("+00:00", "Z"),
            },
            headers=child.headers(operation),
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        today = self.day + timedelta(days=1)
        self.assertEqual(completed.json()["data"]["summary"]["completedOn"], today.isoformat())

        url = f"/api/v1/children/{child_id}/trends"
        response = self.owner.client.get(url, params={"start": today.isoformat(), "end": today.isoformat()})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["data"]
        compare = {entry["key"]: entry for entry in result["comparison"]}
        rate = compare["trainingCompletionRate"]
        self.assertEqual((rate["current"]["value"], rate["baseline"]["value"], rate["delta"]), (100, 0, 100))
        self.assertEqual(rate["deltaUnit"], "percentage_points")
        self.assertIsNone(rate["growthPercent"])
        self.assertEqual(rate["reason"], "BASELINE_ZERO")
        self.assertEqual(rate["baseline"]["period"]["start"], self.day.isoformat())
        duration = compare["trainingDuration"]
        self.assertEqual(duration["current"]["value"], 1200)
        self.assertIsNone(duration["baseline"]["value"])
        self.assertIsNone(duration["delta"])
        self.assertEqual(duration["reason"], "BASELINE_UNAVAILABLE")

        gap = self.day - timedelta(days=1)
        response = self.owner.client.get(url, params={"start": gap.isoformat(), "end": today.isoformat()})
        self.assertEqual(response.status_code, 200, response.text)
        series = response.json()["data"]["series"]
        self.assertEqual(
            [point["value"] for point in series if point["key"] == "trainingCompletionRate"], [None, 0, 100]
        )
        self.assertEqual([point["value"] for point in series if point["key"] == "trainingDuration"], [None, None, 1200])
        self.assertFalse(any(point["key"] in ("pronunciationClarity", "expressionAbility") for point in series))

        later = (today + timedelta(days=1)).isoformat()
        not_finished = self.owner.client.get(url, params={"start": today.isoformat(), "end": later})
        self.assertEqual(not_finished.status_code, 200, not_finished.text)
        self.assertEqual(not_finished.json()["data"]["comparison"][0]["reason"], "FUTURE_WINDOW")
