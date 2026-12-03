SCHEMA = """
CREATE TABLE IF NOT EXISTS product_device_bindings (
    binding_id TEXT PRIMARY KEY NOT NULL,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    device_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('bound','unbinding','unbound')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    adapter_ref TEXT,
    binding_json TEXT NOT NULL,
    telemetry_json TEXT,
    CHECK((status = 'unbound') = (adapter_ref IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS product_device_active_binding ON product_device_bindings(device_id)
WHERE status != 'unbound';
CREATE INDEX IF NOT EXISTS product_device_child_bindings ON product_device_bindings(child_id, status, binding_id);
CREATE TABLE IF NOT EXISTS product_device_discovery (
    discovery_id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('scan','pair')),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    session_id TEXT NOT NULL,
    authority_digest TEXT NOT NULL,
    parent_id TEXT REFERENCES product_device_discovery(discovery_id),
    scope_id TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    platform TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    stopped INTEGER NOT NULL DEFAULT 0 CHECK(stopped IN (0,1)),
    created_at REAL NOT NULL,
    view_json TEXT NOT NULL,
    candidate_json TEXT,
    binding_digest TEXT,
    UNIQUE(actor_id, kind, scope_id, key_digest)
);
CREATE UNIQUE INDEX IF NOT EXISTS product_device_pending_pair ON product_device_discovery(parent_id)
WHERE kind = 'pair' AND stopped = 0 AND json_extract(view_json,'$.status') IN ('waiting','unknown','confirmed');
CREATE TABLE IF NOT EXISTS product_device_binding_claims (
    device_id TEXT PRIMARY KEY NOT NULL,
    pairing_id TEXT UNIQUE NOT NULL REFERENCES product_device_discovery(discovery_id),
    binding_id TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS product_device_binding_keys (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    key_digest TEXT NOT NULL,
    pairing_id TEXT NOT NULL REFERENCES product_device_discovery(discovery_id),
    request_digest TEXT NOT NULL,
    PRIMARY KEY(actor_id, key_digest)
);
CREATE TABLE IF NOT EXISTS product_device_operations (
    operation_id TEXT PRIMARY KEY NOT NULL,
    binding_id TEXT NOT NULL REFERENCES product_device_bindings(binding_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    kind TEXT NOT NULL CHECK(kind IN ('command','unbind','upgrade','recover')),
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    details_json TEXT NOT NULL,
    view_json TEXT NOT NULL,
    UNIQUE(actor_id, binding_id, kind, key_digest)
);
CREATE INDEX IF NOT EXISTS product_device_actions ON product_device_operations(binding_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS product_device_inflight_action ON product_device_operations(binding_id)
WHERE status IN ('queued','sent','unknown','updating','verifying','recovering');
CREATE TABLE IF NOT EXISTS product_device_guardian_proofs (
    digest TEXT PRIMARY KEY NOT NULL,
    scope_digest TEXT NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL
);
"""
