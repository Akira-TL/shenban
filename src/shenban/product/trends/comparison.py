from datetime import date
from typing import Literal

from shenban.product.trends.models import ComparisonReason, MetricComparison, TrendMetric


def compare_metric(current: TrendMetric, baseline: TrendMetric | None, today: date) -> MetricComparison:
    if current.period.end > today:
        return MetricComparison(key=current.key, current=current, baseline=baseline, reason="FUTURE_WINDOW")
    if current.value is None:
        return MetricComparison(key=current.key, current=current, baseline=baseline, reason="CURRENT_UNAVAILABLE")
    if baseline is None or baseline.value is None:
        return MetricComparison(key=current.key, current=current, baseline=baseline, reason="BASELINE_UNAVAILABLE")
    unit: Literal["percentage_points", "ms", "score"] = (
        "percentage_points" if current.unit == "percent" else current.unit
    )
    delta = current.value - baseline.value
    reason: ComparisonReason | None = None
    if baseline.value == 0:
        reason = "BASELINE_ZERO"
    elif baseline.value < 0:
        reason = "BASELINE_NEGATIVE"
    return MetricComparison(
        key=current.key,
        current=current,
        baseline=baseline,
        delta=delta,
        delta_unit=unit,
        growth_percent=100 * delta / baseline.value if reason is None else None,
        reason=reason,
    )
