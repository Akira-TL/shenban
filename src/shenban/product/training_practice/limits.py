import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from pydantic import Field, StrictInt

from shenban.product.errors import ApiModel, ProductError

LimitMinutes = Annotated[StrictInt, Field(ge=1, le=60)]
LimitRevision = Annotated[StrictInt, Field(ge=0)]


class TrainingLimit(ApiModel):
    child_id: UUID
    max_minutes: LimitMinutes | None
    revision: LimitRevision


class TrainingLimitWrite(ApiModel):
    max_minutes: LimitMinutes | None
    expected_revision: LimitRevision


def stored_limit(conn: sqlite3.Connection, child_id: str) -> tuple[int | None, int]:
    table = conn.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_training_limits'"
    ).fetchone()
    if table is None:
        return None, 0
    row = conn.execute(
        "SELECT max_minutes,revision FROM main.product_training_limits WHERE child_id=?", (child_id,)
    ).fetchone()
    return (row[0], row[1]) if row is not None else (None, 0)


def deadline_for(conn: sqlite3.Connection, child_id: str, started_at: float) -> datetime | None:
    minutes, _ = stored_limit(conn, child_id)
    if minutes is None:
        return None
    return datetime.fromtimestamp(started_at, UTC) + timedelta(minutes=minutes)


def read_limit(conn: sqlite3.Connection, child: UUID) -> TrainingLimit:
    minutes, revision = stored_limit(conn, str(child))
    return TrainingLimit(child_id=child, max_minutes=minutes, revision=revision)


def save_limit(conn: sqlite3.Connection, child: UUID, body: TrainingLimitWrite) -> TrainingLimit:
    current = read_limit(conn, child)
    if current.revision != body.expected_revision:
        raise ProductError(
            409, "REVISION_CONFLICT", "训练时限已有更新，请核对当前值", current_revision=current.revision
        )
    if current.max_minutes == body.max_minutes:
        return current
    revision = current.revision + 1
    conn.execute(
        "INSERT INTO product_training_limits (child_id,max_minutes,revision) VALUES (?,?,?) "
        "ON CONFLICT(child_id) DO UPDATE SET max_minutes=excluded.max_minutes,revision=excluded.revision",
        (str(child), body.max_minutes, revision),
    )
    return TrainingLimit(child_id=child, max_minutes=body.max_minutes, revision=revision)
