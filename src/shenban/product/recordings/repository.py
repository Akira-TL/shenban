import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from pydantic import TypeAdapter

from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.recordings.models import RecordingRecord, RecordingView
from shenban.product.recordings.schema import SCHEMA


def initialize_recordings(settings: ProductSettings) -> None:
    with connect(settings) as connection:
        connection.executescript(SCHEMA)


@contextmanager
def recording_connection(settings: ProductSettings) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as connection:
            yield connection
    except sqlite3.Error:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "录音存储当前不可读取，请稍后重试", retryable=True) from None


def load_recording(connection: sqlite3.Connection, recording_id: str) -> RecordingRecord:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute("SELECT * FROM product_recordings WHERE recording_id = ?", (recording_id,)).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可读取的录音")
    try:
        view = RecordingView(
            recording_id=row["recording_id"],
            child_id=row["child_id"],
            consent_ids=TypeAdapter(tuple[str, ...]).validate_json(row["consent_ids_json"]),
            purpose=row["purpose"],
            mime=row["mime"],
            byte_size=row["byte_size"],
            duration_ms=row["duration_ms"],
            sample_rate=row["sample_rate"],
            channels=row["channels"],
            sha256=row["sha256"],
            retention_until=datetime.fromtimestamp(row["retention_until"], UTC),
            status=row["status"],
            revision=row["revision"],
            data_origin=row["data_origin"],
            fixture_provenance=row["fixture_provenance"],
            media_path=f"/api/v1/recordings/{row['recording_id']}/media?purpose={row['purpose']}",
            created_at=datetime.fromtimestamp(row["created_at"], UTC),
            updated_at=datetime.fromtimestamp(
                row["deleted_at"] if row["deleted_at"] is not None else row["created_at"], UTC
            ),
            created_by=row["actor_id"],
        )
        return RecordingRecord(view, int(row["file_device"]), int(row["file_inode"]), int(row["file_modified_ns"]))
    except (ValueError, TypeError, OverflowError, OSError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "录音登记记录暂时无法核对") from None


def require_ready(record: RecordingRecord, now: datetime) -> None:
    if record.view.status == "deleted":
        raise ProductError(410, "RESOURCE_DELETED", "这份录音已删除")
    if record.view.retention_until <= now:
        raise ProductError(410, "RESOURCE_EXPIRED", "这份录音的明确保留期限已结束")
