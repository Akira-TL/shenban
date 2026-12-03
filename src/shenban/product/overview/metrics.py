import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from shenban.product.training_practice.store import INTERVALS


@dataclass(frozen=True)
class TrainingFacts:
    completed: int
    scheduled: int
    duration_ms: int | None
    duration_samples: int


def read_training_facts(
    conn: sqlite3.Connection,
    child_id: str,
    start: date,
    end: date,
    timezone: ZoneInfo,
    now: datetime,
    *,
    reporting_timezone: ZoneInfo | None = None,
) -> TrainingFacts:
    reporting = reporting_timezone or timezone
    last_day = min(end, now.astimezone(reporting).date())
    if last_day < start:
        return TrainingFacts(0, 0, None, 0)

    first = datetime.combine(start, time.min, reporting)
    following = datetime.combine(last_day + timedelta(days=1), time.min, reporting)
    completed, scheduled = scheduled_in_window(conn, child_id, first, following, timezone, now)
    duration_ms, samples = _training_duration(conn, child_id, first.timestamp(), min(following, now).timestamp())
    return TrainingFacts(completed, scheduled, duration_ms, samples)


def scheduled_in_window(
    conn: sqlite3.Connection,
    child_id: str,
    first: datetime,
    following: datetime,
    timezone: ZoneInfo,
    now: datetime,
) -> tuple[int, int]:
    family_today = now.astimezone(timezone).date()
    family_first = first.astimezone(timezone)
    family_following = following.astimezone(timezone)
    first_task_day = family_first.date() + timedelta(days=int(family_first.time() != time.min))
    last_task_day = family_following.date() - timedelta(days=int(family_following.time() == time.min))
    return _scheduled_counts(conn, child_id, first_task_day, min(last_task_day, family_today), family_today)


def _scheduled_counts(
    conn: sqlite3.Connection, child_id: str, first_day: date, last_day: date, today: date
) -> tuple[int, int]:
    if last_day < first_day:
        return 0, 0
    counts = conn.execute(
        "SELECT COUNT(c.completion_event_id), COUNT(*) "
        "FROM product_training_task_instances i JOIN product_plan_versions p "
        "ON p.plan_version_id=i.plan_version_id AND p.child_id=i.child_id "
        "LEFT JOIN product_training_completions c ON i.status='completed' "
        "AND c.completion_event_id=i.completion_event_id AND c.task_instance_id=i.task_instance_id "
        "AND c.child_id=i.child_id "
        "WHERE i.child_id=? AND i.scheduled_date BETWEEN ? AND ? AND i.effective_on<=? "
        "AND i.status<>'withdrawn' AND p.version>0 AND p.status<>'draft'",
        (child_id, first_day.isoformat(), last_day.isoformat(), today.isoformat()),
    ).fetchone()
    return int(counts[0]), int(counts[1])


def _training_duration(
    conn: sqlite3.Connection, child_id: str, window_start: float, window_end: float
) -> tuple[int | None, int]:
    start_us = round(window_start * 1_000_000)
    end_us = round(window_end * 1_000_000)
    if start_us >= end_us:
        return None, 0

    rows: Iterable[tuple[float, str | bytes]] = conn.execute(
        "SELECT started_at,active_intervals FROM product_training_sessions "
        "WHERE child_id=? AND started_at<? AND active_intervals IS NOT NULL",
        (child_id, window_end),
    )
    spans: list[tuple[int, int]] = []
    samples = 0
    for started_at, stored_intervals in rows:
        try:
            intervals = INTERVALS.validate_json(stored_intervals)
        except ValidationError:
            continue
        session_start = round(started_at * 1_000_000)
        clipped: list[tuple[int, int]] = []
        for interval in intervals:
            first = max(start_us, session_start + interval.start_ms * 1000)
            last = min(end_us, session_start + interval.end_ms * 1000)
            if first < last:
                clipped.append((first, last))
        if clipped:
            spans.extend(clipped)
            samples += 1

    total_us = 0
    covered_until = start_us
    spans.sort()
    for first, last in spans:
        if last > covered_until:
            total_us += last - max(first, covered_until)
            covered_until = last
    return total_us // 1000 if samples else None, samples
