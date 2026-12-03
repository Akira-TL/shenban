from shenban.product.recordings.limits import MIN_DURATION_MS, RECOGNITION_DURATION_MS, STANDARD_DURATION_MS, pcm_size

CAPACITY_CONSTRAINT = "recording_capacity_by_purpose"
ORIGIN_CONSTRAINT = "recording_origin_and_fixture"

CORE_IMMUTABLE = """
CREATE TRIGGER IF NOT EXISTS product_recording_core_immutable
BEFORE UPDATE OF recording_id, child_id, actor_id, consent_ids_json, purpose, mime,
byte_size, duration_ms, sample_rate, channels, sha256, retention_until, data_origin,
fixture_provenance, file_device, file_inode, file_modified_ns, created_at, assessment_id ON product_recordings
BEGIN
    SELECT RAISE(ABORT, 'immutable recording core');
END;
"""

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS product_recordings (
    recording_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    consent_ids_json TEXT NOT NULL,
    purpose TEXT NOT NULL,
    mime TEXT NOT NULL CHECK(mime = 'audio/wav'),
    byte_size INTEGER NOT NULL CHECK(byte_size >= 44 AND byte_size <= {pcm_size(RECOGNITION_DURATION_MS)}),
    duration_ms INTEGER NOT NULL CHECK(duration_ms BETWEEN {MIN_DURATION_MS} AND {RECOGNITION_DURATION_MS}),
    sample_rate INTEGER NOT NULL CHECK(sample_rate = 16000),
    channels INTEGER NOT NULL CHECK(channels = 1),
    sha256 TEXT NOT NULL,
    retention_until REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('ready', 'deleted')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    data_origin TEXT NOT NULL,
    fixture_provenance TEXT CHECK(fixture_provenance = 'synthetic-square-wave-400hz-v1'),
    file_device INTEGER NOT NULL,
    file_inode INTEGER NOT NULL,
    file_modified_ns INTEGER NOT NULL,
    created_at REAL NOT NULL,
    deleted_at REAL,
    assessment_id TEXT CHECK(assessment_id IS NULL OR (purpose = 'service' AND fixture_provenance IS NULL)),
    CHECK(status != 'deleted' OR deleted_at IS NOT NULL),
    CONSTRAINT {ORIGIN_CONSTRAINT} CHECK(
        data_origin = 'synthetic' OR (data_origin = 'real' AND fixture_provenance IS NULL)
    ),
    CONSTRAINT {CAPACITY_CONSTRAINT} CHECK(
        (purpose = 'recognition_adaptation' AND fixture_provenance IS NULL)
        OR assessment_id IS NOT NULL
        OR (byte_size <= 1048576 AND duration_ms <= {STANDARD_DURATION_MS})
    )
);
CREATE TABLE IF NOT EXISTS product_recording_stage_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    recording_id TEXT NOT NULL UNIQUE REFERENCES product_recordings(recording_id),
    PRIMARY KEY(actor_id, operation_id)
);
{CORE_IMMUTABLE}
CREATE TRIGGER IF NOT EXISTS product_recording_stage_immutable
BEFORE UPDATE ON product_recording_stage_operations
BEGIN
    SELECT RAISE(ABORT, 'immutable recording stage operation');
END;
"""
