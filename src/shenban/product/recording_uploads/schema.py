import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from shenban.product.database import ProductSettings, connect

REPLAYED_DELETIONS = """
CREATE TABLE IF NOT EXISTS recording_replayed_deletions (
    job_id TEXT PRIMARY KEY,
    recording_id TEXT NOT NULL UNIQUE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    owner_relationship_id TEXT NOT NULL,
    owner_revision INTEGER NOT NULL,
    input_json TEXT NOT NULL,
    operation_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(actor_id,operation_key)
)
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS recording_test_capture_permits (
    permit_id TEXT PRIMARY KEY,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    purpose TEXT NOT NULL, evidence_ref TEXT NOT NULL, valid_until REAL NOT NULL,
    retention_until REAL NOT NULL, revoked_at REAL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS recording_uploads (
    upload_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id), creation_key TEXT NOT NULL,
    request_json TEXT NOT NULL, binding_json TEXT NOT NULL,
    permit_id TEXT REFERENCES recording_test_capture_permits(permit_id),
    state TEXT NOT NULL CHECK(state IN ('reserved','uploaded','queued','ready','failed','cancelled','expired')),
    expires_at REAL NOT NULL, retention_until REAL NOT NULL, created_at REAL NOT NULL,
    UNIQUE(actor_id,creation_key)
);
CREATE INDEX IF NOT EXISTS recording_upload_expiry ON recording_uploads(state,expires_at);
CREATE TABLE IF NOT EXISTS recording_formal_capture_bindings (
    upload_id TEXT PRIMARY KEY REFERENCES recording_uploads(upload_id) ON DELETE CASCADE,
    approval_ref TEXT NOT NULL,
    policy_revision INTEGER NOT NULL CHECK(policy_revision>=1),
    approval_binding TEXT NOT NULL CHECK(length(approval_binding)=64)
);
CREATE TRIGGER IF NOT EXISTS recording_formal_capture_binding_immutable
BEFORE UPDATE ON recording_formal_capture_bindings
BEGIN SELECT RAISE(ABORT, 'immutable formal capture approval'); END;
CREATE TABLE IF NOT EXISTS recording_upload_objects (
    upload_id TEXT PRIMARY KEY REFERENCES recording_uploads(upload_id), payload BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS recording_processing_jobs (
    job_id TEXT PRIMARY KEY, upload_id TEXT NOT NULL UNIQUE REFERENCES recording_uploads(upload_id),
    recording_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL
        CHECK(status IN ('queued','running','succeeded','failed','cancelled')),
    lease_id TEXT, lease_until REAL, error_code TEXT, revision INTEGER NOT NULL,
    created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS recording_job_claim ON recording_processing_jobs(status,lease_until);
CREATE TABLE IF NOT EXISTS recording_complete_keys (
    actor_id TEXT NOT NULL, operation_key TEXT NOT NULL,
    job_id TEXT NOT NULL REFERENCES recording_processing_jobs(job_id),
    PRIMARY KEY(actor_id,operation_key)
);
CREATE TABLE IF NOT EXISTS recording_file_cleanup (
    recording_id TEXT PRIMARY KEY REFERENCES product_recordings(recording_id)
);
CREATE TABLE IF NOT EXISTS recording_deletion_jobs (
    job_id TEXT PRIMARY KEY, recording_id TEXT NOT NULL UNIQUE REFERENCES product_recordings(recording_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id), child_id TEXT NOT NULL,
    owner_relationship_id TEXT NOT NULL, owner_revision INTEGER NOT NULL, input_json TEXT NOT NULL,
    operation_key TEXT NOT NULL, request_digest TEXT NOT NULL, reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','succeeded','failed')), error_code TEXT, revision INTEGER NOT NULL,
    created_at REAL NOT NULL, updated_at REAL NOT NULL, UNIQUE(actor_id, operation_key)
);
CREATE TABLE IF NOT EXISTS recording_publish_intents (
    recording_id TEXT PRIMARY KEY REFERENCES recording_processing_jobs(recording_id)
);
CREATE TRIGGER IF NOT EXISTS recording_upload_identity_immutable
BEFORE UPDATE OF upload_id, actor_id, child_id, creation_key, request_json, binding_json, permit_id,
expires_at, retention_until, created_at ON recording_uploads
BEGIN SELECT RAISE(ABORT, 'immutable upload binding'); END;
"""


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as connection:
        connection.executescript(SCHEMA)
        connection.execute(REPLAYED_DELETIONS)


@contextmanager
def transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    with connect(settings) as connection:
        connection.row_factory = sqlite3.Row
        if write:
            connection.execute("PRAGMA secure_delete = ON")
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield connection
