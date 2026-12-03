from calendar import monthrange
from collections.abc import Iterator
from datetime import date, timedelta

from shenban.product.overview.models import MetricPeriod
from shenban.product.overview.service import window_error
from shenban.product.trends.models import Granularity

MAX_BUCKETS = 366


def previous_period(period: MetricPeriod) -> MetricPeriod | None:
    first = period.start.toordinal()
    length = (period.end - period.start).days + 1
    preceding = first - length
    if preceding < date.min.toordinal():
        return None
    return MetricPeriod(
        start=date.fromordinal(preceding),
        end=date.fromordinal(first - 1),
        timezone=period.timezone,
    )


def bucket_end(start: date, end: date, granularity: Granularity) -> date:
    match granularity:
        case "day":
            return start
        case "week":
            return date.fromordinal(min(end.toordinal(), start.toordinal() + 6 - start.weekday()))
        case "month":
            last = date(start.year, start.month, monthrange(start.year, start.month)[1])
            return min(last, end)


def period_buckets(period: MetricPeriod, granularity: Granularity) -> Iterator[MetricPeriod]:
    first = period.start
    for _ in range(MAX_BUCKETS):
        last = bucket_end(first, period.end, granularity)
        yield MetricPeriod(start=first, end=last, timezone=period.timezone)
        if last == period.end:
            return
        first = last + timedelta(days=1)
    raise window_error("granularity", "所选日期的数据点过多，请选用较大的统计粒度")
