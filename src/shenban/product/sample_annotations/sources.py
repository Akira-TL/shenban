import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TypedDict
from uuid import UUID

from pydantic import TypeAdapter

from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin
from shenban.product.sample_annotations.models import SamplePurpose, SampleSource, SampleSummary
from shenban.product.sample_annotations.store import unavailable

CONSENT_IDS = TypeAdapter(tuple[str, ...])

EXPRESSION_LINKS = """
product_expression_recording_sources link
JOIN product_expression_sessions x USING(session_id)
"""

LIVE_EXPRESSION = """
link.recording_id=r.recording_id AND x.child_id=r.child_id AND x.actor_id=r.actor_id
AND x.data_origin=r.data_origin
AND EXISTS (SELECT 1 FROM json_each(r.consent_ids_json) WHERE value=x.service_consent_id)
AND NOT EXISTS (SELECT 1 FROM product_expression_record_deletions d WHERE d.session_id=x.session_id)
AND NOT EXISTS (SELECT 1 FROM product_data_deletion_expressions d WHERE d.session_id=x.session_id)
AND NOT EXISTS (SELECT 1 FROM product_expression_recovery_sessions d WHERE d.session_id=x.session_id)
AND (SELECT json_extract(v.snapshot_json,'$.status') FROM product_expression_session_versions v
     WHERE v.session_id=x.session_id ORDER BY v.revision DESC LIMIT 1)<>'cancelled'
"""

SOURCES = (
    """
WITH sources AS (
    SELECT s.sample_id,s.recording_id,s.child_id,'collection' AS source,s.collection_id,
           NULL AS assessment_id,NULL AS source_org,s.item_id,s.attempt_id,s.created_at,
           s.recording_revision,s.purpose
    FROM product_collection_samples s JOIN product_collections c USING(collection_id)
    WHERE c.child_id=s.child_id AND c.kind='recognition' AND s.purpose='recognition_adaptation'
    AND NOT EXISTS (SELECT 1 FROM product_collection_sample_removals d WHERE d.sample_id=s.sample_id)
    AND NOT EXISTS (SELECT 1 FROM product_data_deletion_samples d WHERE d.sample_id=s.sample_id)
    UNION ALL
    SELECT r.recording_id,r.recording_id,r.child_id,'expression',NULL,NULL,NULL,NULL,NULL,r.created_at,
           r.revision,r.purpose
    FROM product_recordings r WHERE r.assessment_id IS NULL AND r.purpose='service'
    AND EXISTS (SELECT 1 FROM
"""
    + EXPRESSION_LINKS
    + " WHERE "
    + LIVE_EXPRESSION
    + """
    )
    UNION ALL
    SELECT r.recording_id,r.recording_id,r.child_id,'assessment',NULL,a.assessment_id,a.org_id,
           (SELECT q.question_id FROM product_assessment_answers q
            WHERE q.assessment_id=a.assessment_id AND q.recording_id=r.recording_id LIMIT 1),
           NULL,r.created_at,r.revision,r.purpose
    FROM product_recordings r JOIN product_assessments a ON a.assessment_id=r.assessment_id AND a.child_id=r.child_id
    WHERE a.status<>'cancelled' AND r.purpose='service'
)
"""
)

RECORD_SOURCE = """
FROM sources s
JOIN product_recordings r ON r.recording_id=s.recording_id AND r.child_id=s.child_id
     AND r.revision=s.recording_revision AND r.purpose=s.purpose
JOIN product_children c ON c.child_id=s.child_id AND c.data_origin=r.data_origin AND c.status='active'
"""

LIVE_RECORD = """
r.status='ready' AND r.fixture_provenance IS NULL
AND NOT EXISTS (SELECT 1 FROM product_data_deletion_recordings d WHERE d.recording_id=r.recording_id)
AND NOT EXISTS (SELECT 1 FROM product_data_deletion_children d WHERE d.child_id=r.child_id)
AND EXISTS (SELECT 1 FROM recording_processing_jobs j JOIN recording_uploads u USING(upload_id)
            LEFT JOIN recording_test_capture_permits p ON p.permit_id=u.permit_id
            WHERE j.recording_id=r.recording_id AND j.status='succeeded' AND u.state='ready'
            AND u.child_id=r.child_id AND u.actor_id=r.actor_id AND u.purpose=r.purpose
            AND (u.permit_id IS NULL OR (p.permit_id IS NOT NULL AND p.revoked_at IS NULL)))
"""


@dataclass(frozen=True)
class SampleRecord:
    summary: SampleSummary
    recording_id: UUID
    recording_revision: int
    source_org: UUID | None
    purpose: SamplePurpose
    consent_ids: tuple[str, ...]
    retention_until: datetime


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前范围内可读取的语音样本")


def row_summary(row: sqlite3.Row) -> SampleSummary:
    return SampleSummary(
        sample_id=row["sample_id"],
        child_id=row["child_id"],
        source=row["source"],
        data_origin=row["data_origin"],
        collection_id=row["collection_id"],
        assessment_id=row["assessment_id"],
        item_id=row["item_id"],
        attempt_id=row["attempt_id"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        annotation_status=row["annotation_status"] if "annotation_status" in row.keys() else None,
    )


def sample_record(conn: sqlite3.Connection, sample_id: UUID) -> SampleRecord | None:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    rows = cursor.execute(
        SOURCES
        + "SELECT s.*,r.data_origin,r.consent_ids_json,r.retention_until "
        + RECORD_SOURCE
        + "WHERE s.sample_id=? AND "
        + LIVE_RECORD,
        (str(sample_id),),
    ).fetchmany(2)
    if not rows:
        return None
    if len(rows) != 1:
        raise unavailable()
    row = rows[0]
    return SampleRecord(
        row_summary(row),
        UUID(row["recording_id"]),
        row["recording_revision"],
        UUID(row["source_org"]) if row["source_org"] else None,
        row["purpose"],
        CONSENT_IDS.validate_json(row["consent_ids_json"]),
        datetime.fromtimestamp(row["retention_until"], UTC),
    )


CATALOG_SELECTION = """
SELECT s.*,r.data_origin,
       CASE WHEN r.retention_until<=:now OR (rev.status='draft' AND rev.author_id<>:actor) THEN NULL
            WHEN review.decision='approve' THEN 'approved' WHEN review.decision='return' THEN 'returned'
            ELSE rev.status END AS annotation_status
"""

CATALOG_SCOPE = (
    RECORD_SOURCE
    + """
LEFT JOIN product_sample_annotations a ON a.sample_id=s.sample_id AND a.recording_id=s.recording_id
    AND a.child_id=s.child_id AND a.org_id=:org
LEFT JOIN product_sample_annotation_revisions rev ON rev.annotation_id=a.annotation_id AND rev.revision=(
    SELECT MAX(latest.revision) FROM product_sample_annotation_revisions latest
    WHERE latest.annotation_id=a.annotation_id
)
LEFT JOIN product_sample_annotation_reviews review
    ON review.annotation_id=rev.annotation_id AND review.revision=rev.revision
WHERE s.child_id=:child AND r.data_origin=:origin AND (s.source_org IS NULL OR s.source_org=:org)
AND EXISTS (SELECT 1 FROM json_each(r.consent_ids_json) WHERE value=:service)
AND (
    (s.source<>'collection' AND json_array_length(r.consent_ids_json)=1)
    OR (s.source='collection' AND json_array_length(r.consent_ids_json)=2
        AND EXISTS (SELECT 1 FROM json_each(r.consent_ids_json) WHERE value=:adaptation))
)
AND """
    + LIVE_RECORD
)

PENDING_REVIEW = "r.retention_until>:now AND rev.status='submitted' AND review.decision IS NULL"

CATALOG = (
    SOURCES
    + CATALOG_SELECTION
    + CATALOG_SCOPE
    + """
AND (:assessment IS NULL OR s.assessment_id=:assessment)
AND (:submitted=0 OR ("""
    + PENDING_REVIEW
    + """))
AND (:before IS NULL OR (s.created_at,s.sample_id)<(:before,:last))
ORDER BY s.created_at DESC,s.sample_id DESC LIMIT :limit
"""
)


@dataclass(frozen=True)
class CatalogScope:
    child_id: UUID
    org_id: UUID
    actor_id: str
    data_origin: DataOrigin
    service_consent: str
    adaptation_consent: str | None


class CatalogBindings(TypedDict):
    now: float
    actor: str
    child: str
    org: str
    origin: DataOrigin
    service: str
    adaptation: str | None


def catalog_bindings(scope: CatalogScope, now: datetime) -> CatalogBindings:
    return {
        "now": now.timestamp(),
        "actor": scope.actor_id,
        "child": str(scope.child_id),
        "org": str(scope.org_id),
        "origin": scope.data_origin,
        "service": scope.service_consent,
        "adaptation": scope.adaptation_consent,
    }


def count_pending_reviews(conn: sqlite3.Connection, scope: CatalogScope, now: datetime) -> int:
    return conn.execute(
        SOURCES + "SELECT COUNT(DISTINCT s.sample_id) " + CATALOG_SCOPE + " AND " + PENDING_REVIEW,
        catalog_bindings(scope, now),
    ).fetchone()[0]


def catalog(
    conn: sqlite3.Connection,
    scope: CatalogScope,
    now: datetime,
    *,
    assessment_id: UUID | None,
    submitted: bool,
    before: tuple[float, UUID] | None,
    limit: int,
) -> tuple[SampleSummary, ...]:
    rows = conn.execute(
        CATALOG,
        {
            **catalog_bindings(scope, now),
            "assessment": str(assessment_id) if assessment_id else None,
            "submitted": int(submitted),
            "before": before[0] if before else None,
            "last": str(before[1]) if before else None,
            "limit": limit,
        },
    )
    return tuple(row_summary(row) for row in rows)
