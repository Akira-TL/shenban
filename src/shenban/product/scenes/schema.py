SCHEMA = """
CREATE TABLE IF NOT EXISTS product_scene_catalog (
    version TEXT PRIMARY KEY,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS product_expression_scenes (
    scene_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    normalized_name TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    deleted_at REAL,
    view_json TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS product_expression_scene_names
    ON product_expression_scenes(child_id, normalized_name) WHERE deleted_at IS NULL;
CREATE TABLE IF NOT EXISTS product_scene_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    command_digest TEXT NOT NULL,
    receipt_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, operation_id)
);
CREATE TRIGGER IF NOT EXISTS product_scene_operations_no_update
    BEFORE UPDATE ON product_scene_operations BEGIN
    SELECT RAISE(ABORT, 'scene operation is immutable');
END;
CREATE TRIGGER IF NOT EXISTS product_scene_operations_no_delete
    BEFORE DELETE ON product_scene_operations BEGIN
    SELECT RAISE(ABORT, 'scene operation is immutable');
END;
"""
