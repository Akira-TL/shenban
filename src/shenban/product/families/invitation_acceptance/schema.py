from shenban.product.database import ProductSettings, connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_family_invitation_acceptances (
    invitation_id TEXT PRIMARY KEY REFERENCES product_family_invitations(invitation_id),
    relationship_id TEXT NOT NULL UNIQUE REFERENCES guardian_children(relationship_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    proof_digest TEXT NOT NULL UNIQUE,
    evidence_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    accepted_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS product_family_relationship_permissions (
    relationship_id TEXT PRIMARY KEY REFERENCES guardian_children(relationship_id),
    invitation_id TEXT NOT NULL UNIQUE REFERENCES product_family_invitations(invitation_id),
    permission_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS product_family_acceptance_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    invitation_id TEXT NOT NULL REFERENCES product_family_invitations(invitation_id),
    operation_id TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, operation_id),
    UNIQUE(actor_id, key_digest)
);
CREATE TRIGGER IF NOT EXISTS product_family_acceptance_no_update
BEFORE UPDATE ON product_family_invitation_acceptances
BEGIN SELECT RAISE(ABORT, 'immutable family acceptance'); END;
CREATE TRIGGER IF NOT EXISTS product_family_acceptance_no_delete
BEFORE DELETE ON product_family_invitation_acceptances
BEGIN SELECT RAISE(ABORT, 'immutable family acceptance'); END;
CREATE TRIGGER IF NOT EXISTS product_family_permission_no_update
BEFORE UPDATE ON product_family_relationship_permissions
BEGIN SELECT RAISE(ABORT, 'immutable family permission limit'); END;
CREATE TRIGGER IF NOT EXISTS product_family_permission_no_delete
BEFORE DELETE ON product_family_relationship_permissions
BEGIN SELECT RAISE(ABORT, 'immutable family permission limit'); END;
CREATE TRIGGER IF NOT EXISTS product_family_acceptance_operation_no_update
BEFORE UPDATE ON product_family_acceptance_operations
BEGIN SELECT RAISE(ABORT, 'immutable family acceptance operation'); END;
CREATE TRIGGER IF NOT EXISTS product_family_acceptance_operation_no_delete
BEFORE DELETE ON product_family_acceptance_operations
BEGIN SELECT RAISE(ABORT, 'immutable family acceptance operation'); END;
"""


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as connection:
        connection.executescript(SCHEMA)
