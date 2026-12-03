import sqlite3
from datetime import date, timedelta
from uuid import UUID

from shenban.product.training_completion.models import CompletionReceipt, TrainingFootprints


def consecutive_days(conn: sqlite3.Connection, child_id: str, today: date, include: date | None = None) -> int:
    dates = {
        date.fromisoformat(row[0])
        for row in conn.execute(
            "SELECT DISTINCT completed_on FROM product_training_completions WHERE child_id=? AND completed_on<=?",
            (child_id, today.isoformat()),
        )
    }
    if include is not None and include <= today:
        dates.add(include)
    day = today if today in dates else today - timedelta(days=1)
    total = 0
    while day in dates:
        total += 1
        day -= timedelta(days=1)
    return total


def activity(conn: sqlite3.Connection, child_id: UUID, today: date) -> TrainingFootprints:
    rows = conn.execute(
        "SELECT receipt_json FROM product_training_completions WHERE child_id=? "
        "ORDER BY ended_at DESC,completion_event_id DESC LIMIT 20",
        (str(child_id),),
    )
    actual_today = conn.execute(
        "SELECT COUNT(*) FROM product_training_completions WHERE child_id=? AND completed_on=?",
        (str(child_id), today.isoformat()),
    ).fetchone()[0]
    return TrainingFootprints(
        child_id=child_id,
        local_date=today,
        consecutive_training_days=consecutive_days(conn, str(child_id), today),
        completed_today=actual_today,
        completions=tuple(CompletionReceipt.model_validate_json(row[0]) for row in rows),
    )


def current_receipt(conn: sqlite3.Connection, training_id: UUID) -> CompletionReceipt | None:
    row = conn.execute(
        "SELECT receipt_json FROM product_training_completions WHERE training_session_id=?", (str(training_id),)
    ).fetchone()
    return CompletionReceipt.model_validate_json(row[0]) if row is not None else None


def operation_receipt(
    conn: sqlite3.Connection, actor_id: str, operation_id: UUID
) -> tuple[CompletionReceipt, str] | None:
    row = conn.execute(
        "SELECT c.receipt_json,o.request_digest FROM product_training_completion_operations o "
        "JOIN product_training_completions c USING(completion_event_id) WHERE o.actor_id=? AND o.operation_id=?",
        (actor_id, str(operation_id)),
    ).fetchone()
    return (CompletionReceipt.model_validate_json(row[0]), str(row[1])) if row is not None else None


def remember_operation(
    conn: sqlite3.Connection, actor_id: str, operation_id: UUID, event_id: UUID, digest: str
) -> None:
    conn.execute(
        "INSERT INTO product_training_completion_operations "
        "(actor_id,operation_id,completion_event_id,request_digest) VALUES (?,?,?,?)",
        (actor_id, str(operation_id), str(event_id), digest),
    )
