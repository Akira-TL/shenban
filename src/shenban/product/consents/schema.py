CONSENT_JOBS = """
CREATE TABLE IF NOT EXISTS product_consent_jobs (
    job_id TEXT PRIMARY KEY,
    consent_id TEXT NOT NULL UNIQUE REFERENCES product_consents(consent_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    state_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""

SCHEMA = (
    CONSENT_JOBS
    + """
CREATE TABLE IF NOT EXISTS product_consent_revocations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    consent_id TEXT NOT NULL REFERENCES product_consents(consent_id),
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, consent_id, key_digest)
);
CREATE TABLE IF NOT EXISTS product_outbox (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    child_id TEXT,
    resource_version INTEGER NOT NULL,
    occurred_at REAL NOT NULL,
    payload_json TEXT NOT NULL,
    delivered_at REAL,
    UNIQUE(event_type, resource_id, resource_version)
);
"""
)
