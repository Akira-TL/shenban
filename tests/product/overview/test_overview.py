from datetime import timedelta

from tests.product.training_practice.support import PracticeCase


class OverviewTests(PracticeCase):
    def test_empty_overview_uses_family_date_and_requires_the_current_guardian(self) -> None:
        child_id = self.owner.child.child_id
        path = f"/api/v1/children/{child_id}/overview"
        response = self.owner.client.get(path)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["childId"], child_id)
        self.assertEqual(data["today"], self.day.isoformat())
        self.assertEqual(
            data["period"],
            {
                "start": (self.day - timedelta(days=6)).isoformat(),
                "end": self.day.isoformat(),
                "timezone": "Asia/Shanghai",
            },
        )
        self.assertFalse(data["stale"])
        self.assertEqual(data["todayTasks"], [])
        self.assertIsNone(data["activePlan"])
        self.assertIsNone(data["recentReportId"])
        self.assertEqual(data["reportStatus"], "unavailable")
        measures = {item["key"]: item for item in data["metrics"]}
        rate = measures["trainingCompletionRate"]
        self.assertEqual((rate["value"], rate["denominator"], rate["reason"]), (None, 0, "NO_SCHEDULE"))
        self.assertEqual(
            (measures["trainingDuration"]["value"], measures["trainingDuration"]["reason"]),
            (None, "NO_DURATION_DATA"),
        )
        for name in ("pronunciationClarity", "expressionAbility"):
            self.assertEqual((measures[name]["value"], measures[name]["reason"]), (None, "ASSESSMENT_UNAVAILABLE"))
        denied = self.registered_child().client.get(path)
        self.assertEqual(denied.status_code, 404)
        self.assertNotIn("data", denied.json())
        child = self.child_actor(self.owner)
        self.assertEqual(child.client.get(path).status_code, 403)

    def test_period_rejects_ambiguous_days_and_replaced_family_timezone(self) -> None:
        path = f"/api/v1/children/{self.owner.child.child_id}/overview"
        today = self.day.isoformat()
        for query in (
            [("start", today)],
            [("start", today), ("end", today), ("timezone", "UTC")],
            [("start", today), ("end", today), ("end", today)],
            [("start", "2026-12-1"), ("end", today)],
            [("start", (self.day + timedelta(days=1)).isoformat()), ("end", today)],
        ):
            with self.subTest(query=query):
                result = self.owner.client.get(path, params=query)
                self.assertEqual(result.status_code, 422, result.text)
