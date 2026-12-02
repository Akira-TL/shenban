import sqlite3
from datetime import datetime
from uuid import UUID


def active_samples(connection: sqlite3.Connection, collection: UUID, now: datetime) -> dict[UUID, UUID]:
    rows = connection.execute(
        "SELECT c.item_id,c.sample_id FROM product_collection_confirmed_items c "
        "JOIN product_collection_samples s ON (s.collection_id,s.item_id,s.sample_id) "
        "=(c.collection_id,c.item_id,c.sample_id) "
        "JOIN product_recordings r USING(recording_id) "
        "JOIN recording_processing_jobs j USING(recording_id) JOIN recording_uploads u USING(upload_id) "
        "LEFT JOIN recording_test_capture_permits p ON p.permit_id=u.permit_id "
        "LEFT JOIN product_collection_sample_removals removed ON removed.sample_id=s.sample_id "
        "WHERE c.collection_id=? AND r.status='ready' AND r.retention_until>? AND s.status='succeeded' "
        "AND json_extract(s.report_json,'$.status')='accepted' "
        "AND j.status='succeeded' AND u.state='ready' "
        "AND removed.sample_id IS NULL "
        "AND (u.permit_id IS NULL OR (p.permit_id IS NOT NULL AND p.revoked_at IS NULL)) "
        "ORDER BY c.item_id",
        (str(collection), now.timestamp()),
    )
    return {UUID(item): UUID(sample) for item, sample in rows}
