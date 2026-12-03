import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4, uuid5

from pydantic import TypeAdapter

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.outbox_schema import OUTBOX_SCHEMA
from shenban.product.sample_annotations.models import AnnotationRevision, AnnotationType, SampleSummary

SCHEMA = (
    OUTBOX_SCHEMA
    + """
CREATE TABLE IF NOT EXISTS product_sample_annotations (
    annotation_id TEXT PRIMARY KEY,
    sample_id TEXT NOT NULL,
    recording_id TEXT NOT NULL REFERENCES product_recordings(recording_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id),
    UNIQUE(sample_id,org_id)
);
CREATE INDEX IF NOT EXISTS product_sample_annotations_recording ON product_sample_annotations(recording_id);
CREATE INDEX IF NOT EXISTS product_sample_annotations_child ON product_sample_annotations(child_id);
CREATE TABLE IF NOT EXISTS product_sample_annotation_revisions (
    annotation_id TEXT NOT NULL REFERENCES product_sample_annotations(annotation_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    author_id TEXT NOT NULL REFERENCES identity_users(user_id),
    inference_id TEXT,
    confirmed_text TEXT NOT NULL CHECK(length(confirmed_text) BETWEEN 1 AND 100),
    types_json TEXT NOT NULL,
    note TEXT CHECK(note IS NULL OR length(note) BETWEEN 1 AND 1000),
    status TEXT NOT NULL CHECK(status IN ('draft','submitted')),
    created_at REAL NOT NULL,
    PRIMARY KEY(annotation_id,revision)
);
CREATE TABLE IF NOT EXISTS product_sample_annotation_reviews (
    annotation_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    reviewer_id TEXT NOT NULL REFERENCES identity_users(user_id),
    decision TEXT NOT NULL CHECK(decision IN ('approve','return')),
    reason TEXT CHECK(reason IS NULL OR length(reason) BETWEEN 1 AND 1000),
    reviewed_at REAL NOT NULL,
    CHECK(decision <> 'return' OR reason IS NOT NULL),
    PRIMARY KEY(annotation_id,revision),
    FOREIGN KEY(annotation_id,revision) REFERENCES product_sample_annotation_revisions ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS product_sample_annotation_operations (
    actor_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    annotation_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(actor_id,operation_id),
    FOREIGN KEY(annotation_id,revision) REFERENCES product_sample_annotation_revisions ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS product_annotation_identity_no_update
    BEFORE UPDATE ON product_sample_annotations BEGIN
    SELECT RAISE(ABORT,'annotation source is immutable');
END;
CREATE TRIGGER IF NOT EXISTS product_annotation_revision_no_update
    BEFORE UPDATE ON product_sample_annotation_revisions BEGIN
    SELECT RAISE(ABORT,'annotation revision is immutable');
END;
CREATE TRIGGER IF NOT EXISTS product_annotation_review_no_update
    BEFORE UPDATE ON product_sample_annotation_reviews BEGIN
    SELECT RAISE(ABORT,'annotation review is immutable');
END;
CREATE TRIGGER IF NOT EXISTS product_annotation_independent_review
    BEFORE INSERT ON product_sample_annotation_reviews WHEN NOT EXISTS (
        SELECT 1 FROM product_sample_annotation_revisions r
        WHERE r.annotation_id=NEW.annotation_id AND r.revision=NEW.revision
        AND r.status='submitted' AND r.author_id<>NEW.reviewer_id
    ) BEGIN
    SELECT RAISE(ABORT,'annotation review requires a submitted revision and a different reviewer');
END;
CREATE TRIGGER IF NOT EXISTS product_annotation_erase_recording
    AFTER INSERT ON product_data_deletion_recordings BEGIN
    DELETE FROM product_sample_annotations WHERE recording_id=NEW.recording_id;
END;
CREATE TRIGGER IF NOT EXISTS product_annotation_erase_deleted_recording
    AFTER UPDATE OF status ON product_recordings WHEN NEW.status='deleted' BEGIN
    DELETE FROM product_sample_annotations WHERE recording_id=NEW.recording_id;
END;
CREATE TRIGGER IF NOT EXISTS product_annotation_erase_collection_sample
    AFTER INSERT ON product_data_deletion_samples BEGIN
    DELETE FROM product_sample_annotations WHERE sample_id=NEW.sample_id;
END;
CREATE TRIGGER IF NOT EXISTS product_annotation_erase_child
    AFTER INSERT ON product_data_deletion_children BEGIN
    DELETE FROM product_sample_annotations WHERE child_id=NEW.child_id;
END;
"""
)

LATEST = """
SELECT a.*,r.revision,r.author_id,r.inference_id,r.confirmed_text,r.types_json,r.note,r.status,r.created_at,
       v.reviewer_id,v.decision,v.reason,v.reviewed_at,o.event_id AS approval_event_id
FROM product_sample_annotations a
JOIN product_sample_annotation_revisions r USING(annotation_id)
LEFT JOIN product_sample_annotation_reviews v USING(annotation_id,revision)
LEFT JOIN product_outbox o ON o.event_type='annotation.approved' AND o.resource_id=a.annotation_id
    AND o.resource_version=r.revision AND o.child_id=a.child_id AND o.occurred_at=v.reviewed_at
    AND r.status='submitted' AND v.decision='approve' AND v.reviewer_id<>r.author_id
    AND json_extract(CASE WHEN json_valid(o.payload_json) THEN o.payload_json END,'$.orgId')=a.org_id
    AND json_extract(CASE WHEN json_valid(o.payload_json) THEN o.payload_json END,'$.sampleId')=a.sample_id
"""

TYPES = TypeAdapter(tuple[AnnotationType, ...])


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as conn:
        conn.executescript(SCHEMA)


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "样本和标注资料暂时无法核对，请稍后重试", retryable=True)


@contextmanager
def transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
    except (sqlite3.Error, ValueError, OverflowError):
        raise unavailable() from None


def approval_event(annotation_id: UUID, revision: int) -> UUID:
    return uuid5(annotation_id, f"annotation.approved:{revision}")


def projection(row: sqlite3.Row, *, with_review: bool = True) -> AnnotationRevision:
    decision = row["decision"] if with_review else None
    status = {"approve": "approved", "return": "returned"}.get(decision, row["status"])
    annotation = UUID(row["annotation_id"])
    event = row["approval_event_id"] if decision == "approve" else None
    if event is not None and event != str(approval_event(annotation, row["revision"])):
        event = None
    return AnnotationRevision(
        annotation_id=annotation,
        revision=row["revision"],
        child_id=row["child_id"],
        sample_id=row["sample_id"],
        org_id=row["org_id"],
        inference_id=row["inference_id"],
        confirmed_text=row["confirmed_text"],
        types=TYPES.validate_json(row["types_json"]),
        note=row["note"],
        status=status,
        author_id=row["author_id"],
        reviewer_id=row["reviewer_id"] if decision else None,
        review_reason=row["reason"] if decision else None,
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        reviewed_at=datetime.fromtimestamp(row["reviewed_at"], UTC) if decision else None,
        approval_event_id=event,
    )


def history(
    conn: sqlite3.Connection, sample: SampleSummary, org_id: UUID, *, recording_id: UUID
) -> tuple[AnnotationRevision, ...]:
    rows = conn.execute(
        LATEST + "WHERE a.sample_id=? AND a.org_id=? AND a.child_id=? AND a.recording_id=? ORDER BY r.revision DESC",
        (str(sample.sample_id), str(org_id), str(sample.child_id), str(recording_id)),
    )
    return tuple(projection(row) for row in rows)


def previous_operation(
    conn: sqlite3.Connection, actor: str, operation: UUID, digest: str, *, review: bool
) -> AnnotationRevision | None:
    row = conn.execute(
        LATEST + "JOIN product_sample_annotation_operations op USING(annotation_id,revision) "
        "WHERE op.actor_id=? AND op.operation_id=?",
        (actor, str(operation)),
    ).fetchone()
    if row is None:
        return None
    stored = conn.execute(
        "SELECT request_digest FROM product_sample_annotation_operations WHERE actor_id=? AND operation_id=?",
        (actor, str(operation)),
    ).fetchone()
    if stored[0] != digest:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作编号已有不同的标注请求")
    return projection(row, with_review=review)


def record_action(
    conn: sqlite3.Connection,
    revision: AnnotationRevision,
    *,
    actor: str,
    action: str,
    request_id: str,
    operation: UUID,
    digest: str,
    now: datetime,
) -> UUID | None:
    identifier, child, org = str(revision.annotation_id), str(revision.child_id), str(revision.org_id)
    conn.execute(
        "INSERT INTO product_sample_annotation_operations VALUES (?,?,?,?,?)",
        (actor, str(operation), digest, identifier, revision.revision),
    )
    diff = AuditDiff(fields=("status",), revision=revision.revision)
    conn.execute(
        "INSERT INTO product_audit_events "
        "(audit_id,actor_id,org_id,child_id,resource_type,resource_id,action,diff,"
        "purpose,request_id,server_time,result) "
        "VALUES (?,?,?,?,'annotation',?,?,?,'service',?,?,'success')",
        (str(uuid4()), actor, org, child, identifier, action, diff.model_dump_json(), request_id, now.timestamp()),
    )
    if action == "annotation.approved":
        event = approval_event(revision.annotation_id, revision.revision)
        conn.execute(
            "INSERT INTO product_outbox "
            "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
            "VALUES (?,?,?,?,?,?,json_object('orgId',?,'sampleId',?))",
            (str(event), action, identifier, child, revision.revision, now.timestamp(), org, str(revision.sample_id)),
        )
        return event
    return None
