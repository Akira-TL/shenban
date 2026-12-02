SCHEMA = """
CREATE TABLE IF NOT EXISTS product_expression_sessions (
    session_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    guardian_id TEXT NOT NULL REFERENCES identity_users(user_id),
    family_id TEXT NOT NULL REFERENCES product_families(family_id),
    service_consent_id TEXT NOT NULL REFERENCES product_consents(consent_id),
    data_origin TEXT NOT NULL CHECK(data_origin IN ('real','synthetic')),
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    UNIQUE(actor_id, operation_id)
);
CREATE TABLE IF NOT EXISTS product_expression_session_versions (
    session_id TEXT NOT NULL REFERENCES product_expression_sessions(session_id),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    snapshot_json TEXT NOT NULL,
    PRIMARY KEY(session_id, revision)
);
CREATE TABLE IF NOT EXISTS product_expression_recording_sources (
    session_id TEXT PRIMARY KEY REFERENCES product_expression_sessions(session_id),
    recording_id TEXT NOT NULL REFERENCES product_recordings(recording_id)
);
CREATE INDEX IF NOT EXISTS product_expression_recording_sources_recording
    ON product_expression_recording_sources(recording_id);
CREATE TABLE IF NOT EXISTS product_expression_record_deletions (
    job_id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL UNIQUE REFERENCES product_expression_records(record_id),
    session_id TEXT NOT NULL UNIQUE REFERENCES product_expression_sessions(session_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    relationship_id TEXT NOT NULL,
    relationship_revision INTEGER NOT NULL,
    consent_id TEXT NOT NULL REFERENCES product_consents(consent_id),
    consent_revision INTEGER NOT NULL,
    expected_revision INTEGER NOT NULL CHECK(expected_revision>=1),
    reason TEXT NOT NULL,
    invalidated_exports INTEGER NOT NULL CHECK(invalidated_exports>=0),
    created_at REAL NOT NULL,
    UNIQUE(actor_id,operation_id)
);
INSERT OR IGNORE INTO product_expression_recording_sources (session_id, recording_id)
    SELECT versions.session_id, recordings.recording_id
    FROM product_expression_session_versions versions
    JOIN product_recordings recordings
      ON recordings.recording_id = json_extract(versions.snapshot_json, '$.recordingId')
    WHERE versions.revision = 1;
CREATE TRIGGER IF NOT EXISTS product_expression_session_binding_no_update
    BEFORE UPDATE ON product_expression_sessions BEGIN
    SELECT RAISE(ABORT, 'expression session binding is immutable');
END;
CREATE TRIGGER IF NOT EXISTS product_expression_session_version_no_update
    BEFORE UPDATE ON product_expression_session_versions BEGIN
    SELECT RAISE(ABORT, 'expression session version is immutable');
END;
CREATE TRIGGER IF NOT EXISTS product_expression_session_version_no_delete
    BEFORE DELETE ON product_expression_session_versions BEGIN
    SELECT RAISE(ABORT, 'expression session version is immutable');
END;
"""
