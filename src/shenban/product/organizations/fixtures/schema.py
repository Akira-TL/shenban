SCHEMA = """
CREATE TABLE IF NOT EXISTS product_synthetic_member_policy_history (
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL UNIQUE,
    policy_version TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    request_json TEXT NOT NULL,
    policy_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(org_id, revision),
    UNIQUE(org_id, policy_version),
    CHECK(policy_version = 'synthetic-member-fixture-' || operation_id)
);
CREATE TABLE IF NOT EXISTS product_synthetic_member_policy_current (
    org_id TEXT PRIMARY KEY REFERENCES product_organizations(org_id),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    FOREIGN KEY(org_id, revision) REFERENCES product_synthetic_member_policy_history(org_id, revision)
);
CREATE TRIGGER IF NOT EXISTS product_synthetic_member_policy_history_no_update
BEFORE UPDATE ON product_synthetic_member_policy_history
BEGIN
    SELECT RAISE(ABORT, 'immutable synthetic policy history');
END;
CREATE TRIGGER IF NOT EXISTS product_synthetic_member_policy_history_no_delete
BEFORE DELETE ON product_synthetic_member_policy_history
BEGIN
    SELECT RAISE(ABORT, 'immutable synthetic policy history');
END;
CREATE TRIGGER IF NOT EXISTS product_synthetic_member_policy_history_sequence
BEFORE INSERT ON product_synthetic_member_policy_history
WHEN NEW.revision != COALESCE((SELECT MAX(revision) FROM product_synthetic_member_policy_history
    WHERE org_id = NEW.org_id), 0) + 1
BEGIN
    SELECT RAISE(ABORT, 'nonsequential synthetic policy history');
END;
CREATE TRIGGER IF NOT EXISTS product_synthetic_member_policy_current_initial
BEFORE INSERT ON product_synthetic_member_policy_current
WHEN NEW.revision != 1
BEGIN
    SELECT RAISE(ABORT, 'invalid initial synthetic policy revision');
END;
CREATE TRIGGER IF NOT EXISTS product_synthetic_member_policy_current_next
BEFORE UPDATE ON product_synthetic_member_policy_current
WHEN NEW.org_id != OLD.org_id OR NEW.revision != OLD.revision + 1
BEGIN
    SELECT RAISE(ABORT, 'invalid synthetic policy revision');
END;
CREATE TRIGGER IF NOT EXISTS product_synthetic_member_policy_current_no_delete
BEFORE DELETE ON product_synthetic_member_policy_current
BEGIN
    SELECT RAISE(ABORT, 'synthetic policy pointer cannot be deleted');
END;
"""
