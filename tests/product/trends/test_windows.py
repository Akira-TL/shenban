from datetime import date
from unittest import TestCase

from shenban.product.overview.models import MetricPeriod
from shenban.product.trends.windows import period_buckets, previous_period


class TrendWindowsTests(TestCase):
    def test_weeks_and_months_clip_both_edges(self) -> None:
        period = MetricPeriod(start=date(2024, 2, 28), end=date(2024, 3, 6), timezone="Asia/Shanghai")
        self.assertEqual(
            [(bucket.start, bucket.end) for bucket in period_buckets(period, "week")],
            [(date(2024, 2, 28), date(2024, 3, 3)), (date(2024, 3, 4), date(2024, 3, 6))],
        )
        self.assertEqual(
            [(bucket.start, bucket.end) for bucket in period_buckets(period, "month")],
            [(date(2024, 2, 28), date(2024, 2, 29)), (date(2024, 3, 1), date(2024, 3, 6))],
        )
        preceding = previous_period(period)
        self.assertIsNotNone(preceding)
        assert preceding is not None
        self.assertEqual((preceding.start, preceding.end), (date(2024, 2, 20), date(2024, 2, 27)))
