SCHEMA = """
CREATE TABLE IF NOT EXISTS product_recordings (
    recording_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    consent_ids_json TEXT NOT NULL,
    purpose TEXT NOT NULL,
    mime TEXT NOT NULL CHECK(mime = 'audio/wav'),
    byte_size INTEGER NOT NULL CHECK(byte_size >= 44 AND byte_size <= 1048576),
    duration_ms INTEGER NOT NULL CHECK(duration_ms >= 100 AND duration_ms <= 30000),
    sample_rate INTEGER NOT NULL CHECK(sample_rate = 16000),
    channels INTEGER NOT NULL CHECK(channels = 1),
    sha256 TEXT NOT NULL,
    retention_until REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('ready', 'deleted')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    data_origin TEXT NOT NULL CHECK(data_origin = 'synthetic'),
    fixture_provenance TEXT NOT NULL CHECK(fixture_provenance = 'synthetic-square-wave-400hz-v1'),
    file_device INTEGER NOT NULL,
    file_inode INTEGER NOT NULL,
    file_modified_ns INTEGER NOT NULL,
    created_at REAL NOT NULL,
    deleted_at REAL,
    CHECK(status != 'deleted' OR deleted_at IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS product_recording_stage_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    recording_id TEXT NOT NULL UNIQUE REFERENCES product_recordings(recording_id),
    PRIMARY KEY(actor_id, operation_id)
);
CREATE TRIGGER IF NOT EXISTS product_recording_core_immutable
BEFORE UPDATE OF recording_id, child_id, actor_id, consent_ids_json, purpose, mime,
byte_size, duration_ms, sample_rate, channels, sha256, retention_until, data_origin,
fixture_provenance, file_device, file_inode, file_modified_ns, created_at ON product_recordings
BEGIN
    SELECT RAISE(ABORT, 'immutable recording core');
END;
CREATE TRIGGER IF NOT EXISTS product_recording_stage_immutable
BEFORE UPDATE ON product_recording_stage_operations
BEGIN
    SELECT RAISE(ABORT, 'immutable recording stage operation');
END;
"""
