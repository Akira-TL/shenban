SCHEMA = """
CREATE TABLE IF NOT EXISTS product_family_invitation_revocations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    family_id TEXT NOT NULL REFERENCES product_families(family_id),
    invitation_id TEXT NOT NULL UNIQUE REFERENCES product_family_invitations(invitation_id),
    expected_revision INTEGER NOT NULL CHECK(expected_revision >= 1),
    request_digest TEXT NOT NULL,
    reason TEXT NOT NULL CHECK(length(reason) >= 1 AND length(reason) <= 2000),
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    request_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    data_origin TEXT NOT NULL CHECK(data_origin IN ('synthetic', 'real')),
    PRIMARY KEY(actor_id, operation_id)
);
CREATE TRIGGER IF NOT EXISTS product_family_invitation_revocation_no_update
BEFORE UPDATE ON product_family_invitation_revocations
BEGIN SELECT RAISE(ABORT, 'immutable family invitation revocation'); END;
CREATE TRIGGER IF NOT EXISTS product_family_invitation_revocation_no_delete
BEFORE DELETE ON product_family_invitation_revocations
BEGIN SELECT RAISE(ABORT, 'immutable family invitation revocation'); END;
"""
