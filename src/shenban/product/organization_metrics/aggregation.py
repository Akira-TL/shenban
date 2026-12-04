from bisect import bisect_right
from collections.abc import Iterable
from datetime import date
from statistics import fmean
from uuid import UUID

from shenban.product.organization_metrics.models import CapabilityPoint, CapabilitySeries, CapabilitySummary
from shenban.product.overview.models import MetricPeriod
from shenban.product.reports.capabilities import CapabilityGroup, CapabilityObservation


def summarize(observations: list[CapabilityObservation]) -> CapabilitySummary:
    return CapabilitySummary(
        value=fmean(item.value for item in observations),
        sample_count=sum(item.sample_count for item in observations),
        report_count=len(observations),
        child_count=len({item.child_id for item in observations}),
    )


def capability_series(
    evidence: Iterable[tuple[CapabilityGroup, CapabilityObservation]],
    windows: tuple[MetricPeriod, ...],
    *,
    child_id: UUID | None = None,
    include_summary: bool = False,
) -> tuple[CapabilitySeries, ...]:
    if not windows:
        return ()
    grouped: dict[CapabilityGroup, list[CapabilityObservation]] = {}
    for group, observation in evidence:
        if windows[0].start <= observation.day <= windows[-1].end:
            grouped.setdefault(group, []).append(observation)

    starts = [window.start for window in windows]
    series: list[CapabilitySeries] = []
    for group, observations in sorted(
        grouped.items(),
        key=lambda item: (item[0].metric, item[0].scale_title, item[0].scale_version, item[0].scale_version_id),
    ):
        buckets: dict[date, list[CapabilityObservation]] = {}
        for observation in observations:
            index = bisect_right(starts, observation.day) - 1
            buckets.setdefault(starts[index], []).append(observation)
        points: list[CapabilityPoint] = []
        for window in windows:
            actual = buckets.get(window.start)
            if actual is None:
                continue
            measurement = summarize(actual)
            points.append(
                CapabilityPoint(
                    start=window.start,
                    end=window.end,
                    value=measurement.value,
                    sample_count=measurement.sample_count,
                    report_count=measurement.report_count,
                    child_count=measurement.child_count,
                    report_version_id=actual[0].report_version_id
                    if child_id is not None and len(actual) == 1
                    else None,
                )
            )
        series.append(
            CapabilitySeries(
                metric=group.metric,
                scale_version_id=group.scale_version_id,
                scale_version=group.scale_version,
                scale_title=group.scale_title,
                aggregation=group.method,
                calculation_version="arithmetic-mean-per-report-v1" if include_summary else None,
                summary=summarize(observations) if include_summary else None,
                points=tuple(points),
            )
        )
    return tuple(series)
