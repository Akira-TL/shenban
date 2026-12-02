from datetime import datetime

from shenban.product.errors import FieldError, ProductError
from shenban.product.training_practice.models import ActiveInterval


def validate_intervals(intervals: tuple[ActiveInterval, ...], started_at: float, now: datetime) -> None:
    elapsed_ms = max(0, round((now.timestamp() - started_at) * 1000))
    if any(interval.end_ms > elapsed_ms for interval in intervals):
        field = FieldError(field="activeIntervals", code="INVALID_FIELD", message="练习用时超出会话实际经过时间")
        raise ProductError(422, "VALIDATION_FAILED", "无法核对提交的练习时间", (field,))


def merge_intervals(intervals: tuple[ActiveInterval, ...]) -> tuple[ActiveInterval, ...]:
    merged: list[ActiveInterval] = []
    for current in sorted(intervals, key=lambda entry: (entry.start_ms, entry.end_ms)):
        if merged and current.start_ms <= merged[-1].end_ms:
            previous = merged[-1]
            merged[-1] = ActiveInterval(start_ms=previous.start_ms, end_ms=max(previous.end_ms, current.end_ms))
        else:
            merged.append(current)
    return tuple(merged)
