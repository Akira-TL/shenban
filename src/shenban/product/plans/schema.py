SCHEMA = """
CREATE TABLE IF NOT EXISTS product_plan_versions (
    plan_version_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    version INTEGER NOT NULL CHECK(version>=0),
    revision INTEGER NOT NULL CHECK(revision>=1),
    status TEXT NOT NULL CHECK(status IN ('draft','published','active','superseded','withdrawing','withdrawn')),
    snapshot_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS product_plan_current_draft
ON product_plan_versions(child_id) WHERE status='draft';
CREATE INDEX IF NOT EXISTS product_plan_versions_child
ON product_plan_versions(child_id,created_at DESC,plan_version_id DESC);
CREATE INDEX IF NOT EXISTS product_plan_versions_plan ON product_plan_versions(plan_id);
CREATE TABLE IF NOT EXISTS product_plan_draft_history (
    plan_version_id TEXT NOT NULL REFERENCES product_plan_versions(plan_version_id),
    revision INTEGER NOT NULL CHECK(revision>=1),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    org_id TEXT,
    grant_id TEXT,
    grant_version INTEGER,
    snapshot_json TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    PRIMARY KEY(plan_version_id,revision)
);
CREATE TABLE IF NOT EXISTS product_plan_draft_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    action TEXT NOT NULL CHECK(action IN ('create','replace')),
    idempotency_key TEXT NOT NULL,
    target_id TEXT NOT NULL,
    org_id TEXT,
    identity_provider TEXT NOT NULL,
    identity_subject TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    plan_version_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(actor_id,action,idempotency_key),
    FOREIGN KEY(plan_version_id,revision) REFERENCES product_plan_draft_history(plan_version_id,revision)
);
CREATE INDEX IF NOT EXISTS product_plan_draft_operations_version
ON product_plan_draft_operations(plan_version_id,revision);
"""
