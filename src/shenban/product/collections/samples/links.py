import sqlite3
from datetime import datetime
from uuid import UUID

LIVE_SOURCE = """
JOIN product_recordings r ON r.recording_id=s.recording_id
JOIN recording_processing_jobs j ON j.recording_id=s.recording_id
JOIN recording_uploads u USING(upload_id)
LEFT JOIN recording_test_capture_permits p ON p.permit_id=u.permit_id
LEFT JOIN recording_formal_capture_bindings f ON f.upload_id=u.upload_id
LEFT JOIN product_collection_sample_removals removed ON removed.sample_id=s.sample_id
"""

SOURCE_AVAILABLE = """
r.status='ready' AND r.retention_until>? AND r.revision=s.recording_revision
AND r.child_id=s.child_id AND r.actor_id=s.created_by AND r.purpose=s.purpose
AND j.status='succeeded' AND u.state='ready' AND removed.sample_id IS NULL
AND ((r.data_origin='synthetic' AND (u.permit_id IS NULL OR (p.permit_id IS NOT NULL AND p.revoked_at IS NULL)))
    OR (r.data_origin='real' AND u.permit_id IS NULL AND f.upload_id IS NOT NULL
        AND u.retention_until=r.retention_until))
AND NOT EXISTS (SELECT 1 FROM product_data_deletion_samples d WHERE d.sample_id=s.sample_id)
"""


def active_samples(connection: sqlite3.Connection, collection: UUID, now: datetime) -> dict[UUID, UUID]:
    rows = connection.execute(
        "SELECT c.item_id,c.sample_id FROM product_collection_confirmed_items c "
        "JOIN product_collection_samples s ON (s.collection_id,s.item_id,s.sample_id) "
        "=(c.collection_id,c.item_id,c.sample_id) "
        + LIVE_SOURCE
        + "WHERE c.collection_id=? AND "
        + SOURCE_AVAILABLE
        + "AND s.status='succeeded' AND json_extract(s.report_json,'$.status')='accepted' ORDER BY c.item_id",
        (str(collection), now.timestamp()),
    )
    return {UUID(item): UUID(sample) for item, sample in rows}
