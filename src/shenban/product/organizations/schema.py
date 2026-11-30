SCHEMA = """
CREATE TABLE IF NOT EXISTS product_organizations (
    org_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active', 'suspended')),
    data_origin TEXT NOT NULL CHECK(data_origin IN ('synthetic', 'real')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_users(user_id)
);
CREATE TABLE IF NOT EXISTS product_memberships (
    membership_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES identity_users(user_id),
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id),
    role TEXT NOT NULL CHECK(role IN ('therapist', 'collaborator', 'teacher', 'algorithm', 'annotator',
                                    'support', 'reviewer', 'release_executor', 'admin')),
    resources_json TEXT NOT NULL,
    actions_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('invited', 'active', 'suspended', 'expired')),
    expires_at REAL NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_users(user_id),
    activated_at REAL,
    activation_kind TEXT CHECK(activation_kind IN ('initial_admin', 'accepted_invitation')),
    activation_ref TEXT,
    UNIQUE(user_id, org_id),
    CHECK(status != 'active' OR
          (activated_at IS NOT NULL AND activation_kind IS NOT NULL AND activation_ref IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS product_memberships_user ON product_memberships(user_id, expires_at, membership_id);
CREATE INDEX IF NOT EXISTS product_memberships_org ON product_memberships(org_id, created_at, membership_id);
CREATE TABLE IF NOT EXISTS product_organization_bootstraps (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, operation_id)
);
"""
