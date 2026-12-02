import sqlite3

from shenban.product.deletion_requests.models import ImpactEntry, ImpactSummary, PendingReview, PreviewRequest

TARGETS = """
WITH requested(child_id, whole_child, raw_audio, expressions, recognition, voice) AS (VALUES(?,?,?,?,?,?)),
recordings AS (
    SELECT r.recording_id FROM product_recordings r JOIN requested p USING(child_id)
    WHERE p.whole_child OR p.raw_audio
), sessions AS (
    SELECT s.session_id FROM product_expression_sessions s JOIN requested p USING(child_id)
    WHERE p.whole_child OR EXISTS (
        SELECT 1 FROM product_expression_recording_sources x JOIN recordings USING(recording_id)
        WHERE x.session_id=s.session_id
    ) OR (p.expressions AND EXISTS (
        SELECT 1 FROM product_expression_records x WHERE x.session_id=s.session_id AND x.child_id=s.child_id
    ))
), records AS (
    SELECT r.record_id FROM product_expression_records r JOIN requested p USING(child_id)
    WHERE r.session_id IN (SELECT session_id FROM sessions) OR r.recording_id IN (SELECT recording_id FROM recordings)
), samples AS (
    SELECT s.purpose FROM product_collection_samples s JOIN requested p USING(child_id)
    WHERE p.whole_child OR (p.recognition AND s.purpose='recognition_adaptation')
        OR (p.voice AND s.purpose='voice_synthesis') OR s.recording_id IN (SELECT recording_id FROM recordings)
), adaptation AS (
    SELECT j.job_id FROM product_adaptation_jobs j JOIN requested p USING(child_id)
    WHERE p.whole_child OR p.recognition OR EXISTS (
        SELECT 1 FROM json_each(j.snapshot_json,'$.samples') sample JOIN recordings r
        ON r.recording_id=json_extract(sample.value,'$.audio.recording_id')
    )
)
"""

COUNTS = """
, inventory(resource, quantity) AS (
    SELECT 'child_profile',count(*) FROM product_children c JOIN requested p USING(child_id) WHERE p.whole_child
    UNION ALL SELECT 'guardian_relationships',count(*) FROM guardian_children g JOIN requested p USING(child_id)
        WHERE p.whole_child
    UNION ALL SELECT 'avatar_assets',count(*) FROM product_avatar_assets a JOIN requested p
        ON p.whole_child AND (a.scope_child_id=p.child_id OR a.committed_child_id=p.child_id)
    UNION ALL SELECT 'purpose_consents',count(*) FROM product_consents c JOIN requested p USING(child_id)
        WHERE p.whole_child
    UNION ALL SELECT 'object_grants',count(*) FROM product_grants g JOIN requested p USING(child_id) WHERE p.whole_child
    UNION ALL SELECT 'custom_scenes',count(*) FROM product_expression_scenes s JOIN requested p USING(child_id)
        WHERE p.whole_child
    UNION ALL SELECT 'reading_progress',count(*) FROM book_reading_progress b JOIN requested p USING(child_id)
        WHERE p.whole_child
    UNION ALL SELECT 'reading_drafts',count(*) FROM book_reading_drafts b JOIN requested p USING(child_id)
        WHERE p.whole_child
    UNION ALL SELECT 'recording_entries',count(*) FROM recordings
    UNION ALL SELECT 'recording_uploads',count(*) FROM recording_uploads u JOIN requested p USING(child_id)
        WHERE (p.whole_child OR p.raw_audio) AND u.state IN ('reserved','uploaded','queued')
    UNION ALL SELECT 'expression_sessions',count(*) FROM sessions
    UNION ALL SELECT 'expression_recognition_jobs',count(*) FROM expression_recognition_jobs
        JOIN sessions USING(session_id)
    UNION ALL SELECT 'expression_records',count(*) FROM records
    UNION ALL SELECT 'expression_record_versions',count(*) FROM product_expression_record_versions
        JOIN records USING(record_id)
    UNION ALL SELECT 'playback_attempts',count(*) FROM product_playback_attempts JOIN sessions USING(session_id)
    UNION ALL SELECT 'expression_export_files',count(*) FROM product_expression_exports e
        JOIN requested p USING(child_id)
        WHERE e.status='completed' AND (p.whole_child OR EXISTS (
            SELECT 1 FROM json_each(CAST(e.payload AS TEXT),'$.records') item
            JOIN records r ON r.record_id=json_extract(item.value,'$.recordId')
        ))
    UNION ALL SELECT 'active_expression_exports',count(*) FROM product_expression_exports e
        JOIN requested p USING(child_id)
        WHERE e.status IN ('queued','running') AND (p.whole_child OR p.expressions OR EXISTS (SELECT 1 FROM records))
    UNION ALL SELECT 'recognition_samples',count(*) FROM samples WHERE purpose='recognition_adaptation'
    UNION ALL SELECT 'voice_samples',count(*) FROM samples WHERE purpose='voice_synthesis'
    UNION ALL SELECT 'adaptation_jobs',count(*) FROM adaptation
    UNION ALL SELECT 'recognition_model_references',count(*) FROM product_recognition_candidates c
        JOIN requested p USING(child_id) JOIN adaptation USING(job_id)
)
SELECT resource,quantity FROM inventory ORDER BY resource
"""


def impact_summary(connection: sqlite3.Connection, request: PreviewRequest) -> ImpactSummary:
    selected = request.resource_types
    whole_child = "child_profile" in selected
    raw_audio = "recordings" in selected
    expressions = "expression_records" in selected
    recognition = "recognition_profiles" in selected
    voice = "voice_profiles" in selected
    rows = connection.execute(
        TARGETS + COUNTS, (str(request.child_id), whole_child, raw_audio, expressions, recognition, voice)
    ).fetchall()
    expected_zero: set[str] = set()
    if raw_audio:
        expected_zero.update(("recording_entries", "recording_uploads"))
    if expressions:
        expected_zero.update(("expression_records", "expression_record_versions", "expression_export_files"))
    if recognition:
        expected_zero.update(("recognition_samples", "adaptation_jobs", "recognition_model_references"))
    if voice:
        expected_zero.add("voice_samples")
    inventory = tuple(
        ImpactEntry(resource=resource, count=count)
        for resource, count in rows
        if count or whole_child or resource in expected_zero
    )
    review: list[PendingReview] = ["retention_policy", "backup_recovery"]
    if any(item.resource == "recognition_model_references" and item.count for item in inventory):
        review.append("recognition_model_disposition")
    if whole_child or voice or any(item.resource == "voice_samples" and item.count for item in inventory):
        review.append("voice_model_disposition")
    return ImpactSummary(inventory=inventory, pending_review=tuple(review))
