SCHEMA = """
CREATE TABLE IF NOT EXISTS product_grants (
    grant_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    guardian_id TEXT NOT NULL REFERENCES identity_users(user_id),
    subject_type TEXT NOT NULL CHECK(subject_type IN ('person', 'organization')),
    subject_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('configured', 'active', 'revoked', 'expired')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    grant_version INTEGER NOT NULL CHECK(grant_version >= 1),
    record_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(child_id, subject_type, subject_id)
);
CREATE INDEX IF NOT EXISTS product_grants_child ON product_grants(child_id, created_at, grant_id);
CREATE TABLE IF NOT EXISTS product_grant_history (
    grant_id TEXT NOT NULL REFERENCES product_grants(grant_id),
    revision INTEGER NOT NULL,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    PRIMARY KEY(grant_id, revision)
);
CREATE TABLE IF NOT EXISTS product_grant_operations (
    operation_id TEXT NOT NULL,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, child_id, subject_type, subject_id, key_digest),
    UNIQUE(actor_id, child_id, subject_type, subject_id, operation_id)
);
CREATE TRIGGER IF NOT EXISTS product_grant_history_no_update
BEFORE UPDATE ON product_grant_history BEGIN
    SELECT RAISE(ABORT, 'grant history is immutable');
END;
CREATE TRIGGER IF NOT EXISTS product_grant_history_no_delete
BEFORE DELETE ON product_grant_history BEGIN
    SELECT RAISE(ABORT, 'grant history is immutable');
END;
"""
