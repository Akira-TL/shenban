import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID

from pydantic import TypeAdapter

from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.training_practice.models import ActiveInterval, TrainingSession

INTERVALS = TypeAdapter(tuple[ActiveInterval, ...])


@contextmanager
def transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
    except (sqlite3.Error, OSError, ValueError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "训练会话暂时无法核对，请稍后重试", retryable=True) from None


def stored_session(conn: sqlite3.Connection, training_session_id: UUID) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM product_training_sessions WHERE training_session_id=?", (str(training_session_id),)
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可读取的训练会话")
    return row


def view(row: sqlite3.Row, *, practice_deadline_at: datetime | None = None) -> TrainingSession:
    ended = row["ended_at"]
    return TrainingSession(
        training_session_id=row["training_session_id"],
        child_id=row["child_id"],
        task_instance_id=row["task_instance_id"],
        content_version_id=row["content_version_id"],
        started_at=datetime.fromtimestamp(row["started_at"], UTC),
        practice_deadline_at=practice_deadline_at,
        active_intervals=INTERVALS.validate_json(row["active_intervals"]),
        ended_at=datetime.fromtimestamp(ended, UTC) if ended is not None else None,
        effective_duration_ms=row["effective_duration_ms"],
        status=row["status"],
        revision=row["revision"],
    )
