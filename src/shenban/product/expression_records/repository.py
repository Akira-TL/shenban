import base64
import hashlib
import sqlite3
from binascii import Error as Base64Error
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.child_workspace.access import ActivityAuthority
from shenban.product.errors import ProductError
from shenban.product.expression_records.models import (
    EffectiveFilters,
    ExpressionRecord,
    RecordCursor,
    RecordFilters,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_expression_record_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    record_id TEXT NOT NULL REFERENCES product_expression_records(record_id),
    request_digest TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(actor_id,operation_id),
    FOREIGN KEY(record_id, revision) REFERENCES product_expression_record_versions(record_id, revision)
);
CREATE TABLE IF NOT EXISTS product_expression_record_edits (
    record_id TEXT NOT NULL REFERENCES product_expression_records(record_id),
    revision INTEGER NOT NULL,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    PRIMARY KEY(record_id,revision),
    FOREIGN KEY(record_id,revision) REFERENCES product_expression_record_versions(record_id,revision)
);
"""
SELECT = """
SELECT r.record_id,r.child_id,r.session_id,r.raw_text,v.confirmed_text,v.category,r.duration_ms,
       r.recording_id,r.occurred_at,v.revision,v.confirmed_revision,v.selected_candidate_id
FROM product_expression_records r
JOIN product_expression_sessions e
  ON e.session_id=r.session_id AND e.child_id=r.child_id AND e.actor_id=r.created_by
JOIN product_expression_record_versions v ON v.record_id=r.record_id
WHERE r.child_id=? AND e.family_id=? AND e.guardian_id=? AND e.service_consent_id=? AND e.data_origin=?
  AND NOT EXISTS (SELECT 1 FROM product_expression_record_deletions d WHERE d.record_id=r.record_id)
  AND NOT EXISTS (SELECT 1 FROM product_data_deletion_expressions d WHERE d.record_id=r.record_id)
"""
LATEST = """
 AND v.revision = (
    SELECT MAX(previous.revision) FROM product_expression_record_versions previous WHERE previous.record_id=r.record_id
 )
"""


@dataclass(frozen=True)
class SavedRecord:
    view: ExpressionRecord
    recording_id: UUID | None
    confirmed_revision: int
    selected_candidate_id: str | None


def scope_values(scope: ActivityAuthority) -> tuple[str, ...]:
    activity = scope.activity
    return (
        activity.child_id,
        activity.family_id,
        activity.primary_guardian_id,
        scope.consent_id,
        activity.data_origin,
    )


def bound(value: date | datetime | None, timezone: ZoneInfo, *, end: bool) -> float | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.timestamp()
    day = value + timedelta(days=1) if end else value
    return datetime.combine(day, time.min, tzinfo=timezone).timestamp()


def effective(filters: RecordFilters, scope: ActivityAuthority) -> EffectiveFilters:
    zone = ZoneInfo(scope.activity.timezone)
    try:
        start = bound(filters.start, zone, end=False)
        end = bound(filters.end, zone, end=True)
    except (OverflowError, OSError, ValueError):
        raise ProductError(422, "VALIDATION_FAILED", "日期超出可处理的范围。") from None
    if start is not None and end is not None and start >= end:
        raise ProductError(422, "VALIDATION_FAILED", "结束日期须在开始日期之后或为同一天。")
    return EffectiveFilters(category=filters.category, q=filters.q, start=start, end=end)


def digest(filters: EffectiveFilters) -> str:
    return hashlib.sha256(filters.model_dump_json().encode()).hexdigest()


def decode_cursor(value: str | None, scope: ActivityAuthority, filters: EffectiveFilters) -> RecordCursor | None:
    if value is None:
        return None
    try:
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        cursor = RecordCursor.model_validate_json(decoded)
        if (
            str(cursor.actor_id) != scope.activity.actor_id
            or str(cursor.child_id) != scope.activity.child_id
            or str(cursor.consent_id) != scope.consent_id
            or cursor.filter_digest != digest(filters)
        ):
            raise ValueError
        return cursor
    except (Base64Error, TypeError, ValueError):
        raise ProductError(422, "VALIDATION_FAILED", "列表位置与当前账号、儿童或筛选条件不一致。") from None


def encode_cursor(record: ExpressionRecord, scope: ActivityAuthority, filters: EffectiveFilters) -> str:
    cursor = RecordCursor(
        actor_id=UUID(scope.activity.actor_id),
        child_id=record.child_id,
        consent_id=UUID(scope.consent_id),
        filter_digest=digest(filters),
        occurred_at=record.occurred_at,
        record_id=record.record_id,
    )
    return base64.urlsafe_b64encode(cursor.model_dump_json().encode()).decode().rstrip("=")


def row_record(row: sqlite3.Row) -> SavedRecord:
    view = ExpressionRecord(
        record_id=row["record_id"],
        child_id=row["child_id"],
        session_id=row["session_id"],
        raw_text=row["raw_text"],
        confirmed_text=row["confirmed_text"],
        category=row["category"],
        duration_ms=row["duration_ms"],
        occurred_at=datetime.fromtimestamp(row["occurred_at"], UTC),
        revision=row["revision"],
    )
    media = UUID(row["recording_id"]) if row["recording_id"] else None
    return SavedRecord(view, media, int(row["confirmed_revision"]), row["selected_candidate_id"])


def page_records(
    connection: sqlite3.Connection,
    scope: ActivityAuthority,
    filters: EffectiveFilters,
    after: RecordCursor | None,
    limit: int,
) -> tuple[ExpressionRecord, ...]:
    conditions = [SELECT, LATEST]
    parameters: list[str | int | float] = list(scope_values(scope))
    if filters.category is not None:
        conditions.append(" AND v.category=?")
        parameters.append(filters.category)
    if filters.q:
        conditions.append(" AND (instr(v.confirmed_text,?)>0 OR instr(coalesce(r.raw_text,''),?)>0)")
        parameters.extend((filters.q, filters.q))
    if filters.start is not None:
        conditions.append(" AND r.occurred_at>=?")
        parameters.append(filters.start)
    if filters.end is not None:
        conditions.append(" AND r.occurred_at<?")
        parameters.append(filters.end)
    if after is not None:
        conditions.append(" AND (r.occurred_at,r.record_id)<(?,?)")
        parameters.extend((after.occurred_at.timestamp(), str(after.record_id)))
    conditions.append(" ORDER BY r.occurred_at DESC,r.record_id DESC LIMIT ?")
    parameters.append(limit)
    query = connection.cursor()
    query.row_factory = sqlite3.Row
    return tuple(row_record(row).view for row in query.execute("".join(conditions), parameters))


def by_id(
    connection: sqlite3.Connection, scope: ActivityAuthority, identifier: UUID, revision: int | None = None
) -> SavedRecord | None:
    query = connection.cursor()
    query.row_factory = sqlite3.Row
    parameters = (*scope_values(scope), str(identifier))
    if revision is not None:
        row = query.execute(SELECT + " AND r.record_id=? AND v.revision=?", (*parameters, revision)).fetchone()
    else:
        row = query.execute(SELECT + LATEST + " AND r.record_id=?", parameters).fetchone()
    return row_record(row) if row else None
