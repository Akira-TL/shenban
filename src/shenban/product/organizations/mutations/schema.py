from shenban.product.outbox_schema import OUTBOX_SCHEMA

SCHEMA = (
    OUTBOX_SCHEMA
    + """
CREATE TABLE IF NOT EXISTS product_member_mutation_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id),
    membership_id TEXT NOT NULL REFERENCES product_memberships(membership_id),
    operation_id TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    data_origin TEXT NOT NULL CHECK(data_origin IN ('synthetic', 'real')),
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, org_id, key_digest),
    UNIQUE(actor_id, org_id, operation_id)
);
CREATE TABLE IF NOT EXISTS product_member_permission_history (
    actor_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    membership_id TEXT NOT NULL REFERENCES product_memberships(membership_id),
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL,
    policy_version TEXT,
    request_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, org_id, operation_id),
    FOREIGN KEY(actor_id, org_id, operation_id)
        REFERENCES product_member_mutation_operations(actor_id, org_id, operation_id)
);
CREATE TRIGGER IF NOT EXISTS product_member_permission_history_immutable
BEFORE UPDATE ON product_member_permission_history
BEGIN
    SELECT RAISE(ABORT, 'immutable permission history');
END;
"""
)
