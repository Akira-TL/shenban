from datetime import timedelta

from tests.product.training_practice.support import PracticeCase


class TrendsRouteTests(PracticeCase):
    def test_empty_range_has_no_series_and_uses_the_equal_length_baseline(self) -> None:
        child_id = self.owner.child.child_id
        path = f"/api/v1/children/{child_id}/trends"
        start = self.day - timedelta(days=2)
        query = [
            ("start", start.isoformat()),
            ("end", self.day.isoformat()),
            ("granularity", "week"),
            ("metricKeys", "trainingCompletionRate"),
            ("metricKeys", "pronunciationClarity"),
        ]
        response = self.owner.client.get(path, params=query)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["childId"], child_id)
        self.assertEqual(data["granularity"], "week")
        self.assertEqual(data["series"], [])
        self.assertEqual(
            data["period"], {"start": start.isoformat(), "end": self.day.isoformat(), "timezone": "Asia/Shanghai"}
        )
        rate, clarity = data["comparison"]
        self.assertEqual(rate["current"]["reason"], "NO_SCHEDULE")
        self.assertEqual(clarity["current"]["reason"], "ASSESSMENT_UNAVAILABLE")
        self.assertEqual(rate["baseline"]["period"]["start"], (start - timedelta(days=3)).isoformat())
        self.assertEqual(rate["baseline"]["period"]["end"], (start - timedelta(days=1)).isoformat())
        self.assertIsNone(rate["growthPercent"])
        self.assertEqual(rate["reason"], "CURRENT_UNAVAILABLE")

        outsider = self.registered_child().client.get(path)
        self.assertEqual(outsider.status_code, 404)
        self.assertNotIn("data", outsider.json())

    def test_invalid_dates_granularity_or_repeated_metrics_fail(self) -> None:
        path = f"/api/v1/children/{self.owner.child.child_id}/trends"
        for params in (
            [("start", self.day.isoformat())],
            [("start", "2026-12-1"), ("end", self.day.isoformat())],
            [("start", self.day.isoformat()), ("end", self.day.isoformat()), ("end", self.day.isoformat())],
            [("granularity", "hour")],
            [("metricKeys", "trainingDuration"), ("metricKeys", "trainingDuration")],
        ):
            with self.subTest(params=params):
                self.assertEqual(self.owner.client.get(path, params=params).status_code, 422)
