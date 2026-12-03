import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID

from pydantic import TypeAdapter

from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.recordings.models import RecordingRecord, RecordingView
from shenban.product.recordings.schema import CAPACITY_CONSTRAINT, CORE_IMMUTABLE, ORIGIN_CONSTRAINT, SCHEMA


def initialize_recordings(settings: ProductSettings) -> None:
    with connect(settings) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("BEGIN IMMEDIATE")
        columns = connection.execute("PRAGMA table_info(product_recordings)").fetchall()
        existing = connection.execute(
            "SELECT sql FROM sqlite_schema WHERE type='table' AND name='product_recordings'"
        ).fetchone()
        legacy_fixture = any(row[1] == "fixture_provenance" and row[3] for row in columns)
        has_assessment = any(row[1] == "assessment_id" for row in columns)
        constraints = (CAPACITY_CONSTRAINT, ORIGIN_CONSTRAINT)
        if existing is not None and (
            legacy_fixture or not has_assessment or any(name not in existing[0] for name in constraints)
        ):
            definitions = connection.execute(
                "SELECT sql FROM sqlite_master WHERE tbl_name = 'product_recordings' "
                "AND type IN ('index','trigger') AND sql IS NOT NULL AND name != 'product_recording_core_immutable'"
            ).fetchall()
            table = SCHEMA.partition(";")[0].replace("IF NOT EXISTS product_recordings", "product_recordings_next")
            connection.execute(table)
            fields = "*" if has_assessment else "*, NULL"
            connection.execute(f"INSERT INTO product_recordings_next SELECT {fields} FROM product_recordings")
            connection.execute("DROP TABLE product_recordings")
            connection.execute("ALTER TABLE product_recordings_next RENAME TO product_recordings")
            for (definition,) in definitions:
                connection.execute(definition)
            connection.execute(CORE_IMMUTABLE)
            if (
                connection.execute(
                    "SELECT 1 FROM pragma_foreign_key_check WHERE parent='product_recordings' "
                    "OR \"table\"='product_recordings' LIMIT 1"
                ).fetchone()
                is not None
            ):
                raise ProductError(503, "SERVICE_UNAVAILABLE", "录音登记迁移未能核对全部关联")
        connection.commit()
        connection.execute("PRAGMA foreign_keys = ON")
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
        assessment_id = row["assessment_id"] if "assessment_id" in row.keys() else None
        return RecordingRecord(
            view, int(row["file_device"]), int(row["file_inode"]), int(row["file_modified_ns"]), assessment_id
        )
    except (ValueError, TypeError, OverflowError, OSError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "录音登记记录暂时无法核对") from None


def require_ready(record: RecordingRecord, now: datetime) -> None:
    if record.view.status == "deleted":
        raise ProductError(410, "RESOURCE_DELETED", "这份录音已删除")
    if record.view.retention_until <= now:
        raise ProductError(410, "RESOURCE_EXPIRED", "这份录音的明确保留期限已结束")


def _formal_binding_matches(row: sqlite3.Row, record: RecordingRecord) -> bool:
    from shenban.product.recording_uploads.models import UploadBinding

    approval_ref = row["formal_approval_ref"]
    if not isinstance(approval_ref, str):
        return False
    try:
        identifier = UUID(approval_ref)
        scope = UploadBinding.model_validate_json(row["binding_json"])
    except ValueError:
        return False
    view = record.view
    assessment = str(scope.assessment.reference.assessment_id) if scope.assessment is not None else None
    return (
        view.fixture_provenance is None
        and identifier.int != 0
        and str(identifier) == approval_ref
        and (scope.data_origin, scope.child_id, scope.actor_id, scope.purpose, assessment)
        == (view.data_origin, view.child_id, view.created_by, view.purpose, record.assessment_id)
        and {item.consent_id for item in scope.consent_bindings} == set(view.consent_ids)
    )


def published_upload(connection: sqlite3.Connection, record: RecordingRecord) -> sqlite3.Row | None:
    view = record.view
    if view.data_origin == "synthetic" and view.fixture_provenance is not None:
        return None
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    source = " FROM recording_processing_jobs j JOIN recording_uploads u USING(upload_id) "
    match = "WHERE j.recording_id=? AND j.status='succeeded' AND u.state='ready' AND u.actor_id=? AND u.child_id=? "
    identifiers = (view.recording_id, view.created_by, view.child_id)
    if view.data_origin == "real":
        row = cursor.execute(
            "SELECT u.binding_json,u.permit_id,f.approval_ref AS formal_approval_ref"
            + source
            + "JOIN recording_formal_capture_bindings f ON f.upload_id=u.upload_id "
            + match
            + "AND u.permit_id IS NULL AND u.retention_until=? "
            "AND typeof(f.policy_revision)='integer' AND f.policy_revision>=1 "
            "AND length(f.approval_binding)=64 AND f.approval_binding NOT GLOB '*[^0-9a-f]*'",
            (*identifiers, view.retention_until.timestamp()),
        ).fetchone()
    else:
        row = cursor.execute(
            "SELECT u.binding_json,u.permit_id,NULL AS formal_approval_ref"
            + source
            + "LEFT JOIN recording_test_capture_permits p ON p.permit_id=u.permit_id "
            + match
            + "AND (u.permit_id IS NULL OR (p.permit_id IS NOT NULL AND p.revoked_at IS NULL)) "
            "AND (? IS NULL OR (p.actor_id=u.actor_id AND p.child_id=u.child_id AND p.purpose='service'))",
            (*identifiers, record.assessment_id),
        ).fetchone()
    if row is None or (view.data_origin == "real" and not _formal_binding_matches(row, record)):
        raise ProductError(403, "GRANT_DENIED", "这份录音的处理来源或采集许可已不可用")
    return row
