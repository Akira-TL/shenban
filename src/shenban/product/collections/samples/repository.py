import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.collections.sample_quality.models import QualityReport
from shenban.product.collections.samples.links import LIVE_SOURCE, SOURCE_AVAILABLE, active_samples
from shenban.product.collections.samples.models import Confirmation, QualityJob, SampleStatus, SampleView
from shenban.product.errors import ProductError
from shenban.product.recording_uploads.models import UploadBinding

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_collection_samples (
    sequence INTEGER PRIMARY KEY,
    sample_id TEXT NOT NULL UNIQUE,
    quality_job_id TEXT NOT NULL UNIQUE,
    collection_id TEXT NOT NULL REFERENCES product_collections(collection_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    item_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    recording_id TEXT NOT NULL REFERENCES product_recordings(recording_id),
    recording_revision INTEGER NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_users(user_id),
    purpose TEXT NOT NULL CHECK(purpose IN ('recognition_adaptation','voice_synthesis')),
    authority_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed')),
    report_json TEXT,
    error_code TEXT,
    revision INTEGER NOT NULL CHECK(revision>=1),
    lease_id TEXT,
    lease_until REAL,
    deadline REAL NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    request_id TEXT NOT NULL,
    UNIQUE(collection_id,attempt_id),
    UNIQUE(collection_id,recording_id),
    CHECK((status='succeeded')=(report_json IS NOT NULL)),
    CHECK((status='failed')=(error_code IS NOT NULL)),
    CHECK((status='running')=(lease_id IS NOT NULL AND lease_until IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS product_samples_work ON product_collection_samples(status,sequence)
    WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS product_samples_item_sequence
    ON product_collection_samples(collection_id,item_id,sequence);
CREATE TABLE IF NOT EXISTS product_collection_sample_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('submit','confirm')),
    request_digest TEXT NOT NULL,
    sample_id TEXT NOT NULL REFERENCES product_collection_samples(sample_id),
    confirmation_json TEXT,
    PRIMARY KEY(actor_id,operation_id),
    CHECK((action='confirm')=(confirmation_json IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS product_collection_sample_removals (
    sample_id TEXT PRIMARY KEY REFERENCES product_collection_samples(sample_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    reason TEXT NOT NULL,
    removed_at REAL NOT NULL,
    UNIQUE(actor_id,operation_id)
);
"""


@dataclass(frozen=True)
class SampleWork:
    job: QualityJob
    authority: UploadBinding
    recording_revision: int
    lease_id: str | None
    deadline: float
    request_id: str


def view(row: sqlite3.Row, *, confirmed: bool = False) -> SampleView:
    quality = QualityReport.model_validate_json(row["report_json"]) if row["report_json"] is not None else None
    status: SampleStatus
    if quality is not None:
        status = quality.status
    elif row["status"] == "failed":
        status = "quality_failed"
    else:
        status = "quality_pending"
    return SampleView(
        sample_id=UUID(row["sample_id"]),
        quality_job_id=UUID(row["quality_job_id"]),
        collection_id=UUID(row["collection_id"]),
        child_id=UUID(row["child_id"]),
        item_id=UUID(row["item_id"]),
        attempt_id=UUID(row["attempt_id"]),
        recording_id=UUID(row["recording_id"]),
        purpose=row["purpose"],
        status=status,
        confirmed=confirmed,
        quality=quality,
        revision=row["revision"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
        created_by=UUID(row["created_by"]),
    )


def job_view(row: sqlite3.Row, *, confirmed: bool = False) -> QualityJob:
    sample = view(row, confirmed=confirmed)
    return QualityJob(
        job_id=sample.quality_job_id,
        child_id=sample.child_id,
        status=row["status"],
        sample=sample,
        error_code=row["error_code"],
        revision=sample.revision,
        created_at=sample.created_at,
        updated_at=sample.updated_at,
        created_by=sample.created_by,
    )


def sample_row(
    connection: sqlite3.Connection, identifier: UUID, *, job: bool = False, include_removed: bool = False
) -> sqlite3.Row | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    column = "quality_job_id" if job else "sample_id"
    found: sqlite3.Row | None = cursor.execute(
        "SELECT s.*, removed.sample_id IS NOT NULL AS removed FROM product_collection_samples s "
        "LEFT JOIN product_collection_sample_removals removed USING(sample_id) "
        f"WHERE s.{column}=? AND (? OR removed.sample_id IS NULL) "
        "AND NOT EXISTS (SELECT 1 FROM product_data_deletion_recordings d WHERE d.recording_id=s.recording_id) "
        "AND NOT EXISTS (SELECT 1 FROM product_data_deletion_samples d WHERE d.sample_id=s.sample_id)",
        (str(identifier), include_removed),
    ).fetchone()
    return found


def collection_samples(connection: sqlite3.Connection, collection: UUID, now: datetime) -> tuple[SampleView, ...]:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    selected = set(active_samples(connection, collection, now).values())
    rows = cursor.execute(
        "WITH available AS (SELECT s.* FROM product_collection_samples s "
        + LIVE_SOURCE
        + "WHERE s.collection_id=? AND "
        + SOURCE_AVAILABLE
        + "), "
        "recent AS (SELECT MAX(sequence) AS sequence FROM available GROUP BY item_id), "
        "qualified AS (SELECT MAX(sequence) AS sequence FROM available WHERE status='succeeded' "
        "AND json_extract(report_json,'$.status')='accepted' GROUP BY item_id) "
        "SELECT a.* FROM available a WHERE a.sequence IN (SELECT sequence FROM recent) "
        "OR a.sequence IN (SELECT sequence FROM qualified) "
        "OR EXISTS (SELECT 1 FROM product_collection_confirmed_items c WHERE c.sample_id=a.sample_id) "
        "ORDER BY a.sequence DESC",
        (str(collection), now.timestamp()),
    )
    return tuple(view(row, confirmed=UUID(row["sample_id"]) in selected) for row in rows)


@dataclass(frozen=True)
class Operation:
    action: Literal["submit", "confirm"]
    digest: str
    sample_id: UUID
    confirmation: Confirmation | None


def operation(connection: sqlite3.Connection, actor: str, key: UUID) -> Operation | None:
    if connection.execute(
        "SELECT 1 FROM product_data_deletion_operations WHERE actor_id=? AND operation_id=? AND kind='sample'",
        (actor, str(key)),
    ).fetchone():
        raise ProductError(404, "RESOURCE_NOT_FOUND", "本次样本操作已进入资料处置")
    row = connection.execute(
        "SELECT action,request_digest,sample_id,confirmation_json "
        "FROM product_collection_sample_operations WHERE actor_id=? AND operation_id=?",
        (actor, str(key)),
    ).fetchone()
    if row is None:
        return None
    confirmation = Confirmation.model_validate_json(row[3]) if row[3] is not None else None
    return Operation(row[0], row[1], UUID(row[2]), confirmation)


def removal_operation(connection: sqlite3.Connection, actor: str, key: UUID) -> tuple[str, str] | None:
    row = connection.execute(
        "SELECT sample_id,request_digest FROM product_collection_sample_removals WHERE actor_id=? AND operation_id=?",
        (actor, str(key)),
    ).fetchone()
    return (str(row[0]), str(row[1])) if row is not None else None


def remember(connection: sqlite3.Connection, actor: str, key: UUID, result: Operation) -> None:
    connection.execute(
        "INSERT INTO product_collection_sample_operations "
        "(actor_id,operation_id,action,request_digest,sample_id,confirmation_json) VALUES (?,?,?,?,?,?)",
        (
            actor,
            str(key),
            result.action,
            result.digest,
            str(result.sample_id),
            result.confirmation.model_dump_json() if result.confirmation is not None else None,
        ),
    )


def audit(
    connection: sqlite3.Connection,
    sample: SampleView,
    actor: str,
    action: str,
    request_id: str,
    *,
    result: Literal["success", "failure"] = "success",
) -> None:
    fields = ("status", "quality") if action in ("checked", "failed") else ("status",)
    diff = AuditDiff(fields=fields, revision=sample.revision).model_dump_json()
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,action,"
        "diff,purpose,request_id,server_time,result) VALUES (?,?,?,'collection_sample',?,?,?,?,?,?,?)",
        (
            str(uuid4()),
            actor,
            str(sample.child_id),
            str(sample.sample_id),
            f"collection.sample_{action}",
            diff,
            sample.purpose,
            request_id,
            sample.updated_at.timestamp(),
            result,
        ),
    )
