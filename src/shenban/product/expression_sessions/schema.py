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
