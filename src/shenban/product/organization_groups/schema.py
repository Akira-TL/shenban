SCHEMA = """
CREATE TABLE IF NOT EXISTS product_organization_groups (
    group_id TEXT PRIMARY KEY NOT NULL,
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1)
);
CREATE INDEX IF NOT EXISTS product_organization_groups_org ON product_organization_groups(org_id, group_id);
CREATE TABLE IF NOT EXISTS product_organization_group_children (
    group_id TEXT NOT NULL REFERENCES product_organization_groups(group_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    source_grant_id TEXT NOT NULL REFERENCES product_grants(grant_id) ON DELETE CASCADE,
    PRIMARY KEY(group_id, child_id)
);
CREATE INDEX IF NOT EXISTS product_organization_group_children_grant
    ON product_organization_group_children(source_grant_id);
CREATE INDEX IF NOT EXISTS product_organization_group_children_child ON product_organization_group_children(child_id);
CREATE TRIGGER IF NOT EXISTS product_organization_group_child_erased
AFTER DELETE ON product_organization_group_children
WHEN NOT EXISTS (SELECT 1 FROM product_grants WHERE grant_id = OLD.source_grant_id)
  OR NOT EXISTS (SELECT 1 FROM product_children WHERE child_id = OLD.child_id)
BEGIN
    UPDATE product_organization_groups SET revision = revision + 1 WHERE group_id = OLD.group_id;
END;
CREATE TABLE IF NOT EXISTS product_organization_group_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id) ON DELETE CASCADE,
    group_id TEXT NOT NULL REFERENCES product_organization_groups(group_id) ON DELETE CASCADE,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    name TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(actor_id, org_id, key_digest)
);
CREATE TABLE IF NOT EXISTS product_organization_timezones (
    org_id TEXT PRIMARY KEY NOT NULL REFERENCES product_organizations(org_id) ON DELETE CASCADE,
    timezone TEXT NOT NULL
);
"""
