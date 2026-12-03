from datetime import timedelta
from uuid import uuid4

from tests.product.training_practice.support import SESSIONS
from tests.product.training_practice.test_completion_recording import RecordedCompletionCase


class TrainingOverviewTests(RecordedCompletionCase):
    def test_training_uses_actual_completion_and_intervals_in_the_authorized_period(self) -> None:
        course, (required, _) = self.course(evidence="processed_recording", optional_second=True)
        task = self.assigned(course)
        child_id = self.owner.child.child_id
        path = f"/api/v1/children/{child_id}/overview"
        today = self.day.isoformat()
        selected = {"start": today, "end": today, "timezone": "Asia/Shanghai"}

        planned = self.owner.client.get(path, params=selected)
        self.assertEqual(planned.status_code, 200, planned.text)
        self.assertEqual(planned.headers["Cache-Control"], "no-store")
        before = planned.json()["data"]
        metrics = {metric["key"]: metric for metric in before["metrics"]}
        progress = metrics["trainingCompletionRate"]
        self.assertEqual((progress["numerator"], progress["denominator"], progress["value"]), (0, 1, 0))
        self.assertIsNone(metrics["trainingDuration"]["value"])
        self.assertEqual(before["todayTasks"][0]["taskInstanceId"], task)
        active_version = before["activePlan"]["planVersionId"]
        self.assertEqual(before["todayTasks"][0]["planVersionId"], active_version)

        child, training = self.begin(course, task)
        self.recorded_attempt(child, training, required.item_id)
        op = str(uuid4())
        submitted = child.client.post(
            f"{SESSIONS}/{training.training_session_id}/complete",
            json={
                "operationId": op,
                "expectedRevision": 2,
                "endedAt": self.now.isoformat().replace("+00:00", "Z"),
            },
            headers=child.headers(op),
        )
        self.assertEqual(submitted.status_code, 200, submitted.text)
        event = submitted.json()["data"]["completionEventId"]
        observed = self.owner.client.get(path, params={**selected, "end": (self.day + timedelta(days=3)).isoformat()})
        self.assertEqual(observed.status_code, 200, observed.text)
        actual = observed.json()["data"]
        self.assertEqual(actual["todayTasks"][0]["completionEventId"], event)
        self.assertEqual(actual["todayTasks"][0]["status"], "completed")
        self.assertEqual(actual["activePlan"]["planVersionId"], active_version)
        measures = {metric["key"]: metric for metric in actual["metrics"]}
        rate = measures["trainingCompletionRate"]
        duration = measures["trainingDuration"]
        self.assertEqual((rate["value"], rate["numerator"], rate["denominator"]), (100, 1, 1))
        self.assertEqual((duration["value"], duration["sampleCount"], duration["unit"]), (1200, 1, "ms"))
        self.assertTrue(all(metric["period"] == actual["period"] for metric in actual["metrics"]))
        self.assertTrue(all(metric["updatedAt"] == actual["updatedAt"] for metric in actual["metrics"]))
        yesterday = (self.day - timedelta(days=1)).isoformat()
        prior = self.owner.client.get(path, params={"start": yesterday, "end": yesterday})
        self.assertEqual(prior.status_code, 200, prior.text)
        prior_data = prior.json()["data"]
        self.assertIsNone(prior_data["metrics"][0]["value"])
        self.assertEqual(prior_data["todayTasks"], actual["todayTasks"])
