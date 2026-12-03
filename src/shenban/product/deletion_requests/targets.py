import json
import sqlite3
from datetime import datetime

from shenban.product.deletion_requests.child_records import ASSESSMENTS, FAMILY_OBSERVATIONS, REPORT_EXPORTS, REPORTS
from shenban.product.deletion_requests.inventory import TARGETS, plan_versions, target_parameters, voice_plan
from shenban.product.deletion_requests.models import PreviewRequest, VoiceErasurePlan
from shenban.product.identity.store import secret_digest

FROZEN_TARGETS = """
SELECT 'recording',recording_id,revision,NULL FROM recordings
UNION ALL SELECT 'upload',upload_id,state,NULL FROM uploads
UNION ALL SELECT 'expression',s.session_id,
    (SELECT max(revision) FROM product_expression_session_versions v WHERE v.session_id=s.session_id),
    (SELECT max(revision) FROM product_expression_record_versions v JOIN product_expression_records r USING(record_id)
        WHERE r.session_id=s.session_id)
    FROM sessions s
UNION ALL SELECT 'sample',sample_id,revision,NULL FROM samples
UNION ALL SELECT 'adaptation',job_id,revision,NULL FROM adaptation
UNION ALL SELECT 'child',c.child_id,c.revision,NULL FROM product_children c JOIN requested p USING(child_id)
    WHERE p.whole_child
UNION ALL SELECT 'avatar',asset_id,byte_size,NULL FROM avatars
UNION ALL SELECT 'consent',consent_id,revision,NULL FROM product_consents JOIN requested p USING(child_id)
    WHERE p.whole_child
UNION ALL SELECT 'family',relationship_id,revision,NULL FROM guardian_children JOIN requested p USING(child_id)
    WHERE p.whole_child
UNION ALL SELECT 'invitation',invitation_id,revision,NULL FROM product_family_invitations
    JOIN requested p USING(child_id)
    WHERE p.whole_child
UNION ALL SELECT 'grant',grant_id,revision,NULL FROM product_grants JOIN requested p USING(child_id) WHERE p.whole_child
UNION ALL SELECT 'scene',scene_id,revision,NULL FROM product_expression_scenes JOIN requested p USING(child_id)
    WHERE p.whole_child
UNION ALL SELECT 'reading',book_version_id,revision,NULL FROM book_reading_progress JOIN requested p USING(child_id)
    WHERE p.whole_child
ORDER BY 1,2
"""


def fingerprint(connection: sqlite3.Connection, scope: PreviewRequest, voices: VoiceErasurePlan | None = None) -> str:
    cursor = connection.cursor()
    cursor.row_factory = None
    rows = cursor.execute(TARGETS + FROZEN_TARGETS, target_parameters(scope)).fetchall()
    if scope.whole_child:
        child_id = str(scope.child_id)
        rows.extend(
            ("training_plan", version_id, revision, None)
            for version_id, revision in plan_versions(connection, child_id)
        )
        rows.extend(
            ("family_observation", observation_id, revision, None)
            for observation_id, revision in FAMILY_OBSERVATIONS.versions(connection, child_id)
        )
        rows.extend(
            ("assessment", assessment_id, revision, None)
            for assessment_id, revision in ASSESSMENTS.versions(connection, child_id)
        )
        rows.extend(
            ("report_version", version_id, revision, None)
            for version_id, revision in REPORTS.versions(connection, child_id)
        )
        rows.extend(
            ("report_export", export_id, revision, None)
            for export_id, revision in REPORT_EXPORTS.versions(connection, child_id)
        )
    frozen = voices if voices is not None else voice_plan(connection, scope)
    if frozen.targets or frozen.sample_ids or frozen.reuse_ids:
        rows.append(("voice_disposition", frozen.model_dump_json(), None, None))
    return secret_digest(json.dumps(rows))


def register(connection: sqlite3.Connection, scope: PreviewRequest, job_id: str) -> int:
    parameters = target_parameters(scope)
    connection.execute(
        TARGETS + "INSERT INTO product_data_deletion_expressions(session_id,record_id,actor_id,operation_id,job_id) "
        "SELECT s.session_id,r.record_id,s.actor_id,s.operation_id,? FROM sessions s "
        "LEFT JOIN product_expression_records r ON r.session_id=s.session_id AND r.child_id=?",
        (*parameters, job_id, str(scope.child_id)),
    )
    expressions = connection.execute("SELECT changes()").fetchone()[0]
    connection.execute(
        TARGETS + "INSERT INTO product_data_deletion_uploads(upload_id,job_id) SELECT upload_id,? FROM uploads",
        (*parameters, job_id),
    )
    uploads = connection.execute("SELECT changes()").fetchone()[0]
    connection.execute(
        TARGETS + "INSERT INTO product_data_deletion_samples(sample_id,job_id,collection_id,attempt_id) "
        "SELECT sample_id,?,collection_id,attempt_id FROM samples",
        (*parameters, job_id),
    )
    samples = connection.execute("SELECT changes()").fetchone()[0]
    connection.execute(
        TARGETS
        + "INSERT INTO product_data_deletion_recordings(recording_id,job_id) SELECT recording_id,? FROM recordings",
        (*parameters, job_id),
    )
    recordings = connection.execute("SELECT changes()").fetchone()[0]
    return int(expressions) + int(uploads) + int(samples) + int(recordings)


def restrict_media(connection: sqlite3.Connection, job_id: str, child_id: str, now: datetime) -> None:
    connection.execute(
        "UPDATE product_recordings SET status='deleted',revision=revision+1,deleted_at=? WHERE status='ready' "
        "AND child_id=? AND recording_id IN (SELECT recording_id FROM product_data_deletion_recordings WHERE job_id=?)",
        (now.timestamp(), child_id, job_id),
    )
    connection.execute(
        "UPDATE recording_uploads SET state='cancelled' WHERE state IN ('reserved','uploaded','queued') "
        "AND upload_id IN (SELECT upload_id FROM product_data_deletion_uploads WHERE job_id=?)",
        (job_id,),
    )
    connection.execute(
        "UPDATE recording_processing_jobs SET status='cancelled',lease_id=NULL,lease_until=NULL,"
        "error_code='RECORDING_DELETION_REQUESTED',revision=revision+1,updated_at=? "
        "WHERE status IN ('queued','running') AND upload_id IN ("
        "SELECT upload_id FROM product_data_deletion_uploads WHERE job_id=?)",
        (now.timestamp(), job_id),
    )
    connection.execute(
        "DELETE FROM recording_upload_objects WHERE upload_id IN ("
        "SELECT upload_id FROM product_data_deletion_uploads WHERE job_id=?)",
        (job_id,),
    )
    connection.execute(
        "UPDATE product_collection_samples SET status='failed',error_code='RECORDING_DELETION_REQUESTED',"
        "revision=revision+1,updated_at=?,lease_id=NULL,lease_until=NULL WHERE status IN ('queued','running') "
        "AND child_id=? AND sample_id IN (SELECT sample_id FROM product_data_deletion_samples WHERE job_id=?)",
        (now.timestamp(), child_id, job_id),
    )
    for table in ("product_collection_sample_operations", "product_collection_sample_removals"):
        connection.execute(
            "INSERT OR IGNORE INTO product_data_deletion_operations(actor_id,operation_id,kind) "
            f"SELECT actor_id,operation_id,'sample' FROM {table} WHERE sample_id IN ("
            "SELECT sample_id FROM product_data_deletion_samples WHERE job_id=?)",
            (job_id,),
        )
