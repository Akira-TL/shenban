SCHEMA = """
CREATE TABLE IF NOT EXISTS product_family_relationship_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    relationship_id TEXT NOT NULL REFERENCES guardian_children(relationship_id),
    owner_relationship_id TEXT NOT NULL REFERENCES guardian_children(relationship_id),
    owner_relationship_revision INTEGER NOT NULL CHECK(owner_relationship_revision >= 1),
    operation_id TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, operation_id),
    UNIQUE(actor_id, key_digest)
);
CREATE TABLE IF NOT EXISTS product_family_relationship_revocations (
    relationship_id TEXT PRIMARY KEY REFERENCES guardian_children(relationship_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    FOREIGN KEY(actor_id, operation_id) REFERENCES product_family_relationship_operations(actor_id, operation_id)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE TRIGGER IF NOT EXISTS product_family_relationship_operation_no_update
BEFORE UPDATE ON product_family_relationship_operations
BEGIN SELECT RAISE(ABORT, 'immutable relationship operation'); END;
CREATE TRIGGER IF NOT EXISTS product_family_relationship_operation_no_delete
BEFORE DELETE ON product_family_relationship_operations
BEGIN SELECT RAISE(ABORT, 'immutable relationship operation'); END;
CREATE TRIGGER IF NOT EXISTS product_family_relationship_history_no_update
BEFORE UPDATE ON product_family_relationship_revocations
BEGIN SELECT RAISE(ABORT, 'immutable relationship history'); END;
CREATE TRIGGER IF NOT EXISTS product_family_relationship_history_no_delete
BEFORE DELETE ON product_family_relationship_revocations
BEGIN SELECT RAISE(ABORT, 'immutable relationship history'); END;
"""
