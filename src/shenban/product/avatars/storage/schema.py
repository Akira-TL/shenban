SCHEMA = """
CREATE TABLE IF NOT EXISTS product_avatar_assets (
    asset_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES identity_users(user_id),
    scope_child_id TEXT REFERENCES product_children(child_id),
    onboarding_consent_id TEXT REFERENCES onboarding_preparations(consent_id),
    committed_child_id TEXT REFERENCES product_children(child_id),
    width INTEGER NOT NULL CHECK(width = 512),
    height INTEGER NOT NULL CHECK(height = 512),
    byte_size INTEGER NOT NULL CHECK(byte_size > 0 AND byte_size <= 819200),
    mime_type TEXT NOT NULL CHECK(mime_type = 'image/webp'),
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    data_origin TEXT NOT NULL CHECK(data_origin IN ('real', 'synthetic')),
    CHECK((scope_child_id IS NULL) != (onboarding_consent_id IS NULL))
);
CREATE INDEX IF NOT EXISTS avatar_expiry ON product_avatar_assets(expires_at);
CREATE INDEX IF NOT EXISTS avatar_child ON product_avatar_assets(committed_child_id);
CREATE TABLE IF NOT EXISTS product_avatar_uploads (
    owner_id TEXT NOT NULL REFERENCES identity_users(user_id),
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    PRIMARY KEY(owner_id, key_digest)
);
CREATE INDEX IF NOT EXISTS avatar_upload_resource ON product_avatar_uploads(owner_id, asset_id);
"""
