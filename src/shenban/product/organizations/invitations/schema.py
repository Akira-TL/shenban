SCHEMA = """
CREATE TABLE IF NOT EXISTS product_member_policy_versions (
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id),
    policy_version TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    policy_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(org_id, policy_version)
);
CREATE TABLE IF NOT EXISTS product_member_invitations (
    invitation_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id),
    inviter_id TEXT NOT NULL REFERENCES identity_users(user_id),
    inviter_provider TEXT NOT NULL,
    inviter_subject TEXT NOT NULL,
    inviter_membership_id TEXT NOT NULL REFERENCES product_memberships(membership_id),
    inviter_membership_revision INTEGER NOT NULL,
    invitee_identity_hash TEXT NOT NULL,
    recipient_ref TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    resources_json TEXT NOT NULL,
    actions_json TEXT NOT NULL,
    expires_at REAL NOT NULL,
    member_expires_at REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('invited', 'accepted', 'expired', 'revoked')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    policy_version TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    token_digest TEXT NOT NULL,
    accepted_by TEXT REFERENCES identity_users(user_id),
    membership_id TEXT REFERENCES product_memberships(membership_id),
    accepted_at REAL,
    data_origin TEXT NOT NULL CHECK(data_origin IN ('synthetic', 'real')),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    CHECK(status != 'accepted' OR (accepted_by IS NOT NULL AND membership_id IS NOT NULL AND accepted_at IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS product_pending_member_invitation
ON product_member_invitations(org_id, invitee_identity_hash) WHERE status = 'invited';
CREATE INDEX IF NOT EXISTS product_member_invitations_org
ON product_member_invitations(org_id, created_at, invitation_id);
CREATE TABLE IF NOT EXISTS product_member_invitation_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id),
    kind TEXT NOT NULL CHECK(kind IN ('create', 'accept', 'revoke')),
    resource_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, org_id, kind, key_digest),
    UNIQUE(actor_id, org_id, operation_id)
);
CREATE TABLE IF NOT EXISTS product_synthetic_invitation_evidence (
    proof_digest TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES identity_users(user_id),
    invitation_id TEXT NOT NULL REFERENCES product_member_invitations(invitation_id),
    evidence_json TEXT NOT NULL,
    valid_until REAL NOT NULL,
    used_at REAL,
    used_invitation_id TEXT REFERENCES product_member_invitations(invitation_id)
);
CREATE TABLE IF NOT EXISTS product_invitation_acceptance_evidence (
    invitation_id TEXT PRIMARY KEY REFERENCES product_member_invitations(invitation_id),
    user_id TEXT NOT NULL REFERENCES identity_users(user_id),
    proof_digest TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    accepted_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS product_member_invitation_revocations (
    invitation_id TEXT PRIMARY KEY REFERENCES product_member_invitations(invitation_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    revoked_at REAL NOT NULL
);
CREATE TRIGGER IF NOT EXISTS product_member_invitation_immutable
BEFORE UPDATE OF org_id, inviter_id, inviter_provider, inviter_subject, inviter_membership_id,
inviter_membership_revision, invitee_identity_hash, recipient_ref, name, role, resources_json,
actions_json, expires_at, member_expires_at, policy_version, policy_digest, token_digest, data_origin
ON product_member_invitations
BEGIN
    SELECT RAISE(ABORT, 'immutable invitation');
END;
"""
