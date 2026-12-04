import sqlite3

BINDING_ERASURE_SCOPES = """
CREATE TABLE IF NOT EXISTS product_data_deletion_device_scopes (
    job_id TEXT PRIMARY KEY REFERENCES product_data_deletion_jobs(job_id)
);
"""

BINDING_DISPOSITIONS = """
CREATE TABLE IF NOT EXISTS product_data_deletion_device_bindings (
    binding_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES product_data_deletion_jobs(job_id),
    target_json TEXT NOT NULL,
    requested_at REAL,
    released_at REAL
);
"""

BINDING_DISPOSITIONS_INDEX = """
CREATE INDEX IF NOT EXISTS product_data_deletion_device_bindings_job
    ON product_data_deletion_device_bindings(job_id,released_at);
"""

PAIRING_ERASURE_SCOPES = """
CREATE TABLE IF NOT EXISTS product_data_deletion_device_pairing_scopes (
    job_id TEXT PRIMARY KEY REFERENCES product_data_deletion_jobs(job_id)
);
"""

PAIRING_DISPOSITIONS = """
CREATE TABLE IF NOT EXISTS product_data_deletion_device_pairings (
    pairing_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES product_data_deletion_jobs(job_id),
    binding_id TEXT NOT NULL,
    target_json TEXT NOT NULL,
    adapter_ref TEXT,
    checked_at REAL,
    requested_at REAL,
    resolved_at REAL
);
"""

PAIRING_DISPOSITIONS_INDEX = """
CREATE INDEX IF NOT EXISTS product_data_deletion_device_pairings_job
    ON product_data_deletion_device_pairings(job_id,resolved_at,checked_at);
"""

VOICE_DISPOSITIONS = """
CREATE TABLE IF NOT EXISTS product_data_deletion_voices (
    job_id TEXT NOT NULL REFERENCES product_data_deletion_jobs(job_id),
    voice_job_id TEXT NOT NULL,
    target_json TEXT NOT NULL,
    available_at REAL NOT NULL,
    receipt_json TEXT,
    PRIMARY KEY(job_id,voice_job_id)
);
"""

SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS product_data_deletion_proofs (
    digest TEXT PRIMARY KEY,
    binding_digest TEXT NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL
);
CREATE TABLE IF NOT EXISTS product_data_deletion_jobs (
    job_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    identity_provider TEXT NOT NULL,
    identity_subject TEXT NOT NULL,
    relationship_id TEXT NOT NULL,
    relationship_revision INTEGER NOT NULL,
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    impact_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed')),
    revision INTEGER NOT NULL CHECK(revision>=1),
    invalidated_exports INTEGER NOT NULL DEFAULT 0 CHECK(invalidated_exports>=0),
    result_json TEXT,
    error_code TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(actor_id,operation_id),
    CHECK((status='succeeded')=(result_json IS NOT NULL)),
    CHECK((status='failed')=(error_code IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS product_data_deletion_pending
    ON product_data_deletion_jobs(child_id) WHERE status IN ('queued','running','failed');
CREATE TABLE IF NOT EXISTS product_data_deletion_policy_bindings (
    job_id TEXT NOT NULL PRIMARY KEY REFERENCES product_data_deletion_jobs(job_id) ON DELETE CASCADE,
    approval_ref TEXT NOT NULL CHECK(length(trim(approval_ref))>0),
    policy_revision INTEGER NOT NULL CHECK(typeof(policy_revision)='integer' AND policy_revision>=1)
);
CREATE TRIGGER IF NOT EXISTS product_data_deletion_policy_binding_immutable
BEFORE UPDATE ON product_data_deletion_policy_bindings
BEGIN
    SELECT RAISE(ABORT, 'immutable deletion policy binding');
END;
CREATE TABLE IF NOT EXISTS product_data_deletion_gateway_evidence (
    evidence_digest TEXT NOT NULL PRIMARY KEY CHECK(
        typeof(evidence_digest)='text' AND length(evidence_digest)=64
        AND evidence_digest NOT GLOB '*[^0-9a-f]*'
    ),
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS product_data_deletion_gateway_evidence_expiry
    ON product_data_deletion_gateway_evidence(expires_at);
CREATE TABLE IF NOT EXISTS product_data_deletion_expressions (
    session_id TEXT PRIMARY KEY,
    record_id TEXT UNIQUE,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    job_id TEXT NOT NULL REFERENCES product_data_deletion_jobs(job_id),
    UNIQUE(actor_id,operation_id)
);
CREATE INDEX IF NOT EXISTS product_data_deletion_expressions_job ON product_data_deletion_expressions(job_id);
CREATE TABLE IF NOT EXISTS product_data_deletion_recordings (
    recording_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES product_data_deletion_jobs(job_id),
    disposed_at REAL
);
CREATE INDEX IF NOT EXISTS product_data_deletion_recordings_job ON product_data_deletion_recordings(job_id,disposed_at);
CREATE TABLE IF NOT EXISTS product_data_deletion_uploads (
    upload_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES product_data_deletion_jobs(job_id),
    disposed_at REAL
);
CREATE INDEX IF NOT EXISTS product_data_deletion_uploads_job ON product_data_deletion_uploads(job_id,disposed_at);
CREATE TABLE IF NOT EXISTS product_data_deletion_samples (
    sample_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES product_data_deletion_jobs(job_id),
    collection_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    UNIQUE(collection_id,attempt_id)
);
CREATE INDEX IF NOT EXISTS product_data_deletion_samples_job ON product_data_deletion_samples(job_id);
CREATE TABLE IF NOT EXISTS product_data_deletion_adaptations (
    adaptation_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES product_data_deletion_jobs(job_id),
    profile_id TEXT UNIQUE,
    disposed_at REAL
);
CREATE INDEX IF NOT EXISTS product_data_deletion_adaptations_job
    ON product_data_deletion_adaptations(job_id,disposed_at);
CREATE TABLE IF NOT EXISTS product_data_deletion_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('adaptation','sample')),
    PRIMARY KEY (actor_id,operation_id,kind)
);
CREATE TABLE IF NOT EXISTS product_data_deletion_children (
    child_id TEXT PRIMARY KEY REFERENCES product_children(child_id),
    job_id TEXT NOT NULL UNIQUE REFERENCES product_data_deletion_jobs(job_id),
    disposed_at REAL
);
CREATE TABLE IF NOT EXISTS product_data_deletion_avatars (
    asset_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES product_data_deletion_jobs(job_id),
    byte_size INTEGER NOT NULL,
    disposed_at REAL
);
CREATE INDEX IF NOT EXISTS product_data_deletion_avatars_job ON product_data_deletion_avatars(job_id,disposed_at);
"""
    + VOICE_DISPOSITIONS
    + BINDING_ERASURE_SCOPES
    + BINDING_DISPOSITIONS
    + BINDING_DISPOSITIONS_INDEX
    + PAIRING_ERASURE_SCOPES
    + PAIRING_DISPOSITIONS
    + PAIRING_DISPOSITIONS_INDEX
)

ERASURE_GUARD = """
CREATE TRIGGER product_expression_session_version_no_delete
BEFORE DELETE ON product_expression_session_versions
WHEN NOT EXISTS (
    SELECT 1 FROM product_data_deletion_expressions target JOIN product_data_deletion_jobs job USING(job_id)
    WHERE target.session_id=OLD.session_id AND job.status='running'
) AND NOT EXISTS (
    SELECT 1 FROM product_expression_recovery_sessions WHERE session_id=OLD.session_id AND applied=0
) BEGIN
    SELECT RAISE(ABORT, 'expression session version is immutable');
END
"""

RECOVERED_SESSIONS = """
CREATE TABLE IF NOT EXISTS product_expression_recovery_sessions (
    session_id TEXT PRIMARY KEY,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    job_id TEXT NOT NULL UNIQUE,
    removal_actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    removal_operation_id TEXT NOT NULL,
    command_json TEXT NOT NULL,
    applied INTEGER NOT NULL CHECK(applied IN (0,1)),
    UNIQUE(actor_id,operation_id),
    UNIQUE(removal_actor_id,removal_operation_id)
)
"""


def prepare_expression_erasure(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")
    connection.execute(RECOVERED_SESSIONS)
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='product_expression_session_version_no_delete'"
    ).fetchone()
    if row is None or "product_expression_recovery_sessions" not in str(row[0]):
        connection.execute("DROP TRIGGER IF EXISTS product_expression_session_version_no_delete")
        connection.execute(ERASURE_GUARD)
