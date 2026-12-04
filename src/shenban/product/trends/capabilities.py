from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from statistics import fmean
from zoneinfo import ZoneInfo

from shenban.product.assessment_scales.models import CapabilityMetric
from shenban.product.overview.models import MetricKey, MetricPeriod
from shenban.product.reports.capabilities import CapabilityGroup, CapabilityObservation
from shenban.product.trends.comparison import compare_metric
from shenban.product.trends.models import AssessmentSource, MetricComparison, TrendMetric

ASSESSMENT_KEYS = frozenset({"pronunciationClarity", "expressionAbility"})


@dataclass(frozen=True)
class AssessmentSeries:
    points: tuple[TrendMetric, ...]
    comparison: MetricComparison


def requested_key(metric: CapabilityMetric) -> MetricKey:
    return "pronunciationClarity" if metric == "pronunciationClarity" else "expressionAbility"


def measurement(
    source: AssessmentSource, observations: list[CapabilityObservation], period: MetricPeriod, now: datetime
) -> TrendMetric:
    return TrendMetric(
        key=requested_key(source.metric),
        value=fmean(item.value for item in observations) if observations else None,
        unit="score",
        sample_count=sum(item.sample_count for item in observations),
        period=period,
        calculation_version=f"assessment-capability-v1/{source.scale_version_id}/{source.method}/{source.metric}",
        updated_at=now,
        reason=None if observations else "ASSESSMENT_UNAVAILABLE",
        assessment_source=source,
        report_count=len(observations),
    )


def assessment_series(
    evidence: Iterable[tuple[CapabilityGroup, CapabilityObservation]],
    period: MetricPeriod,
    preceding: MetricPeriod | None,
    windows: tuple[MetricPeriod, ...],
    keys: tuple[MetricKey, ...],
    now: datetime,
) -> dict[MetricKey, list[AssessmentSeries]]:
    first_day = preceding.start if preceding is not None else period.start
    grouped: dict[CapabilityGroup, list[CapabilityObservation]] = {}
    for group, item in evidence:
        if first_day <= item.day <= period.end and requested_key(group.metric) in keys:
            grouped.setdefault(group, []).append(item)

    starts = [window.start for window in windows]
    today = now.astimezone(ZoneInfo(period.timezone)).date()
    results: dict[MetricKey, list[AssessmentSeries]] = {}
    for group, observations in sorted(
        grouped.items(), key=lambda item: (item[0].metric, item[0].scale_title, item[0].scale_version_id)
    ):
        current: list[CapabilityObservation] = []
        baseline: list[CapabilityObservation] = []
        by_window: dict[date, list[CapabilityObservation]] = {}
        for item in observations:
            if item.day < period.start:
                baseline.append(item)
                continue
            current.append(item)
            start = starts[bisect_right(starts, item.day) - 1]
            by_window.setdefault(start, []).append(item)

        source = AssessmentSource(
            metric=group.metric,
            scale_version_id=group.scale_version_id,
            scale_version=group.scale_version,
            scale_title=group.scale_title,
            method=group.method,
        )
        current_value = measurement(source, current, period, now)
        previous_value = measurement(source, baseline, preceding, now) if preceding is not None else None
        active_windows = windows if current else ()
        points = tuple(measurement(source, by_window.get(window.start, []), window, now) for window in active_windows)
        results.setdefault(current_value.key, []).append(
            AssessmentSeries(points, compare_metric(current_value, previous_value, today))
        )
    return results
