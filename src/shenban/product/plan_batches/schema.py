SCHEMA = """
CREATE TABLE IF NOT EXISTS product_plan_batch_previews (
    preview_hash TEXT PRIMARY KEY,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    session_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    group_id TEXT,
    operation_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    template_version_id TEXT NOT NULL REFERENCES product_plan_versions(plan_version_id) ON DELETE CASCADE,
    template_json TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    retry_batch_id TEXT,
    batch_revision INTEGER,
    UNIQUE(actor_id, operation_key)
);
CREATE TABLE IF NOT EXISTS product_plan_batches (
    batch_id TEXT PRIMARY KEY,
    preview_hash TEXT NOT NULL UNIQUE REFERENCES product_plan_batch_previews(preview_hash) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1)
);
CREATE TABLE IF NOT EXISTS product_plan_batch_targets (
    preview_hash TEXT NOT NULL REFERENCES product_plan_batch_previews(preview_hash) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    frozen_json TEXT NOT NULL,
    PRIMARY KEY(preview_hash,child_id)
);
CREATE TABLE IF NOT EXISTS product_plan_batch_operations (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id TEXT NOT NULL UNIQUE,
    batch_id TEXT NOT NULL REFERENCES product_plan_batches(batch_id) ON DELETE CASCADE,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    kind TEXT NOT NULL CHECK(kind IN ('publish','retry','withdraw')),
    operation_key TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    reason TEXT,
    created_at REAL NOT NULL,
    UNIQUE(actor_id, kind, operation_key)
);
CREATE INDEX IF NOT EXISTS product_plan_batch_operations_batch
ON product_plan_batch_operations(batch_id,sequence);
CREATE TABLE IF NOT EXISTS product_plan_batch_attempts (
    operation_id TEXT NOT NULL REFERENCES product_plan_batch_operations(operation_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    frozen_json TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','published','failed','withdrawal_requested')),
    error_code TEXT,
    publication_json TEXT,
    withdrawal_id TEXT,
    PRIMARY KEY(operation_id,child_id)
);
"""
