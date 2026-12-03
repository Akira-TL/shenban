import json
import sqlite3
from uuid import UUID

from shenban.product.deletion_requests.child_records import ASSESSMENTS, FAMILY_OBSERVATIONS, REPORT_EXPORTS, REPORTS
from shenban.product.deletion_requests.models import (
    ImpactEntry,
    ImpactSummary,
    PendingReview,
    PreviewRequest,
    VoiceErasurePlan,
)
from shenban.product.personal_voice.deletion import find_targets, has_table

TARGETS = """
WITH requested(child_id, whole_child, raw_audio, expressions, recognition, voice) AS (VALUES(?,?,?,?,?,?)),
avatars AS (
    SELECT a.asset_id,a.byte_size FROM product_avatar_assets a JOIN requested p ON p.whole_child
    WHERE a.scope_child_id=p.child_id OR a.committed_child_id=p.child_id OR EXISTS (
        SELECT 1 FROM onboarding_preparations o WHERE o.consent_id=a.onboarding_consent_id AND o.child_id=p.child_id
    )
),
recordings AS (
    SELECT r.recording_id,r.revision FROM product_recordings r JOIN requested p USING(child_id)
    WHERE (p.whole_child OR p.raw_audio) AND NOT EXISTS (
        SELECT 1 FROM product_data_deletion_recordings d WHERE d.recording_id=r.recording_id
    ) AND (r.status='ready' OR EXISTS (SELECT 1 FROM recording_file_cleanup c WHERE c.recording_id=r.recording_id)
        OR EXISTS (SELECT 1 FROM recording_deletion_jobs j
            WHERE j.recording_id=r.recording_id AND j.status!='succeeded')
        OR EXISTS (SELECT 1 FROM product_collection_samples s WHERE s.recording_id=r.recording_id)
        OR EXISTS (SELECT 1 FROM product_expression_recording_sources s WHERE s.recording_id=r.recording_id)
        OR EXISTS (SELECT 1 FROM product_expression_records s WHERE s.recording_id=r.recording_id)
        OR EXISTS (SELECT 1 FROM product_adaptation_jobs j,json_each(j.snapshot_json,'$.samples') sample
            WHERE j.child_id=r.child_id AND json_extract(sample.value,'$.audio.recording_id')=r.recording_id))
), uploads AS (
    SELECT u.upload_id,u.state FROM recording_uploads u JOIN requested p USING(child_id)
    WHERE (p.whole_child OR p.raw_audio) AND NOT EXISTS (
        SELECT 1 FROM product_data_deletion_uploads d WHERE d.upload_id=u.upload_id
    ) AND (u.state IN ('reserved','uploaded','queued') OR EXISTS (
        SELECT 1 FROM recording_upload_objects o WHERE o.upload_id=u.upload_id
    ) OR EXISTS (
        SELECT 1 FROM recording_processing_jobs j JOIN recording_publish_intents i USING(recording_id)
        WHERE j.upload_id=u.upload_id
    ))
), sessions AS (
    SELECT s.session_id,s.actor_id,s.operation_id FROM product_expression_sessions s JOIN requested p USING(child_id)
    WHERE p.whole_child OR EXISTS (
        SELECT 1 FROM product_expression_recording_sources x JOIN recordings USING(recording_id)
        WHERE x.session_id=s.session_id
    ) OR EXISTS (
        SELECT 1 FROM product_expression_records x WHERE x.session_id=s.session_id AND x.child_id=s.child_id
        AND (p.expressions OR x.recording_id IN (SELECT recording_id FROM recordings))
    )
), records AS (
    SELECT r.record_id FROM product_expression_records r JOIN requested p USING(child_id)
    WHERE r.session_id IN (SELECT session_id FROM sessions) OR r.recording_id IN (SELECT recording_id FROM recordings)
), samples AS (
    SELECT s.sample_id,s.revision,s.purpose,s.collection_id,s.attempt_id
    FROM product_collection_samples s JOIN requested p USING(child_id)
    WHERE (p.whole_child OR (p.recognition AND s.purpose='recognition_adaptation')
        OR (p.voice AND s.purpose='voice_synthesis') OR s.recording_id IN (SELECT recording_id FROM recordings))
        AND NOT EXISTS (SELECT 1 FROM product_data_deletion_samples d WHERE d.sample_id=s.sample_id)
), adaptation AS (
    SELECT j.job_id,j.revision FROM product_adaptation_jobs j JOIN requested p USING(child_id)
    WHERE (p.whole_child OR p.recognition OR EXISTS (
        SELECT 1 FROM json_each(j.snapshot_json,'$.samples') sample JOIN recordings r
        ON r.recording_id=json_extract(sample.value,'$.audio.recording_id')
    )) AND NOT EXISTS (SELECT 1 FROM product_data_deletion_adaptations d WHERE d.adaptation_id=j.job_id)
)
"""

COUNTS = """
, inventory(resource, quantity) AS (
    SELECT 'child_profile',count(*) FROM product_children c JOIN requested p USING(child_id) WHERE p.whole_child
    UNION ALL SELECT 'guardian_relationships',count(*) FROM guardian_children g JOIN requested p USING(child_id)
        WHERE p.whole_child
    UNION ALL SELECT 'avatar_assets',count(*) FROM avatars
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
    UNION ALL SELECT 'recording_uploads',count(*) FROM uploads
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


def target_parameters(request: PreviewRequest) -> tuple[str, bool, bool, bool, bool, bool]:
    selected = request.resource_types
    return (
        str(request.child_id),
        "child_profile" in selected,
        "recordings" in selected,
        "expression_records" in selected,
        "recognition_profiles" in selected,
        request.includes_voice_samples,
    )


def voice_plan(
    connection: sqlite3.Connection, request: PreviewRequest, *, job_id: str | None = None
) -> VoiceErasurePlan:
    if not request.includes_voices:
        return VoiceErasurePlan()
    parameters = target_parameters(request)
    recordings: frozenset[str] = frozenset()
    if request.includes_recordings and not request.whole_child:
        rows = (
            connection.execute(TARGETS + "SELECT recording_id FROM recordings", parameters)
            if job_id is None
            else (
                connection.execute(
                    "SELECT recording_id FROM product_data_deletion_recordings WHERE job_id=?", (job_id,)
                )
            )
        )
        recordings = frozenset(str(row[0]) for row in rows)
    targets = find_targets(
        connection,
        request.child_id,
        all_voices=request.whole_child or request.includes_voice_samples,
        version=request.voice_version_id,
        recordings=recordings,
    )
    samples: tuple[UUID, ...] = ()
    if request.includes_voice_samples and not request.whole_child:
        rows = connection.execute(
            TARGETS + "SELECT sample_id FROM samples WHERE purpose='voice_synthesis' ORDER BY sample_id",
            parameters,
        )
        samples = tuple(UUID(row[0]) for row in rows)
    reuses: tuple[UUID, ...] = ()
    all_reuses = request.whole_child or request.includes_voice_samples
    if (all_reuses or recordings) and has_table(connection, "product_voice_sample_reuses"):
        reused = connection.execute(
            "SELECT reuse_id FROM product_voice_sample_reuses WHERE child_id=? "
            "AND (? OR recording_id IN (SELECT value FROM json_each(?))) ORDER BY reuse_id",
            (str(request.child_id), all_reuses, json.dumps(sorted(recordings))),
        )
        reuses = tuple(UUID(row[0]) for row in reused)
    return VoiceErasurePlan(targets=targets, sample_ids=samples, reuse_ids=reuses)


def plan_versions(connection: sqlite3.Connection, child_id: str) -> tuple[tuple[str, int], ...]:
    found = connection.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_plan_versions'"
    ).fetchone()
    if found is None:
        return ()
    return tuple(
        (str(version_id), int(revision))
        for version_id, revision in connection.execute(
            "SELECT plan_version_id,revision FROM product_plan_versions WHERE child_id=? ORDER BY plan_version_id",
            (child_id,),
        )
    )


def impact_summary(
    connection: sqlite3.Connection, request: PreviewRequest, *, voices: VoiceErasurePlan | None = None
) -> ImpactSummary:
    parameters = target_parameters(request)
    child_id, whole_child, raw_audio, expressions, recognition, voice = parameters
    rows = connection.execute(TARGETS + COUNTS, parameters).fetchall()
    expected_zero: set[str] = set()
    if raw_audio:
        expected_zero.update(("recording_entries", "recording_uploads"))
    if expressions:
        expected_zero.update(("expression_records", "expression_record_versions", "expression_export_files"))
    if recognition:
        expected_zero.update(("recognition_samples", "adaptation_jobs", "recognition_model_references"))
    if voice:
        expected_zero.add("voice_samples")
    voice_scope = voices if voices is not None else voice_plan(connection, request)
    extra_voice_samples = len(voice_scope.reuse_ids)
    inventory = tuple(
        ImpactEntry(resource=resource, count=count + (extra_voice_samples if resource == "voice_samples" else 0))
        for resource, count in rows
        if count or whole_child or resource in expected_zero or (resource == "voice_samples" and extra_voice_samples)
    )
    if whole_child:
        inventory += (
            ImpactEntry(resource="family_observations", count=FAMILY_OBSERVATIONS.count(connection, child_id)),
            ImpactEntry(resource="assessment_tasks", count=ASSESSMENTS.count(connection, child_id)),
            ImpactEntry(resource="assessment_report_versions", count=REPORTS.count(connection, child_id)),
            ImpactEntry(resource="report_exports", count=REPORT_EXPORTS.count(connection, child_id)),
        )
    plans = plan_versions(connection, child_id) if whole_child else ()
    if plans:
        inventory += (ImpactEntry(resource="training_plan_versions", count=len(plans)),)
    if "voice_profiles" in request.resource_types or voice_scope.targets:
        inventory += (
            ImpactEntry(resource="voice_model_jobs", count=len(voice_scope.targets)),
            ImpactEntry(
                resource="voice_profile_versions", count=sum(item.voice_id is not None for item in voice_scope.targets)
            ),
        )
    review: list[PendingReview] = ["retention_policy", "backup_recovery"]
    if any(item.resource in ("recognition_model_references", "adaptation_jobs") and item.count for item in inventory):
        review.append("recognition_model_disposition")
    if whole_child or "voice_profiles" in request.resource_types or any(item.contacted for item in voice_scope.targets):
        review.append("voice_model_disposition")
    return ImpactSummary(inventory=inventory, pending_review=tuple(review))
