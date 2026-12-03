import sqlite3
from datetime import date, timedelta
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.training_completion.models import CompletionReceipt, TrainingFootprints, TrainingHistoryEntry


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


def training_history(
    conn: sqlite3.Connection, child_id: UUID, after: UUID | None, limit: int
) -> tuple[tuple[TrainingHistoryEntry, ...], str | None]:
    key = str(child_id)
    condition = ""
    arguments: list[str | int | float] = [key]
    if after is not None:
        anchor = conn.execute(
            "SELECT ended_at FROM product_training_completions WHERE child_id=? AND completion_event_id=?",
            (key, str(after)),
        ).fetchone()
        if anchor is None:
            raise ProductError(422, "VALIDATION_FAILED", "当前儿童的训练流水翻页位置无效")
        condition = " AND (ended_at, completion_event_id) < (?, ?)"
        arguments.extend((anchor["ended_at"], str(after)))
    arguments.append(limit + 1)
    rows = conn.execute(
        "SELECT receipt_json FROM product_training_completions WHERE child_id=?"
        + condition
        + " ORDER BY ended_at DESC,completion_event_id DESC LIMIT ?",
        arguments,
    ).fetchall()
    entries = tuple(history_entry(CompletionReceipt.model_validate_json(row[0])) for row in rows[:limit])
    return entries, str(entries[-1].completion_event_id) if len(rows) > limit else None


def history_entry(receipt: CompletionReceipt) -> TrainingHistoryEntry:
    summary = receipt.summary
    return TrainingHistoryEntry(
        completion_event_id=receipt.completion_event_id,
        ended_at=receipt.ended_at,
        completed_on=summary.completed_on,
        kind="free" if receipt.task_instance_id is None else "plan",
        effective_duration_ms=summary.effective_duration_ms,
        completed_item_count=summary.completed_item_count,
        skipped_item_count=summary.skipped_item_count,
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
