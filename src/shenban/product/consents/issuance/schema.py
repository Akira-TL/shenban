SCHEMA = """
CREATE TABLE IF NOT EXISTS product_consent_creations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    operation_id TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, child_id, operation_id),
    UNIQUE(actor_id, child_id, key_digest)
);
CREATE TABLE IF NOT EXISTS product_consent_evidence (
    consent_id TEXT PRIMARY KEY REFERENCES product_consents(consent_id),
    identity_provider TEXT NOT NULL,
    evidence_ref TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(identity_provider, evidence_ref)
);
CREATE TABLE IF NOT EXISTS synthetic_consent_permissions (
    evidence_ref TEXT PRIMARY KEY,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    binding_digest TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    valid_until REAL NOT NULL,
    used_consent_id TEXT REFERENCES product_consents(consent_id)
);
"""
