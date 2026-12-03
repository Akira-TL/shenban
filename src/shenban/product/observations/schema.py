SCHEMA = """
CREATE TABLE IF NOT EXISTS product_family_observations (
    observation_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    author_id TEXT NOT NULL REFERENCES identity_users(user_id),
    observed_date TEXT NOT NULL,
    text TEXT NOT NULL CHECK(length(text) BETWEEN 1 AND 2000),
    revision INTEGER NOT NULL CHECK(revision>=1)
);
CREATE INDEX IF NOT EXISTS product_family_observations_period
ON product_family_observations(child_id,observed_date DESC,observation_id DESC);
CREATE TABLE IF NOT EXISTS product_family_observation_operations (
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    identity_provider TEXT NOT NULL,
    identity_subject TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    response_json TEXT NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
CREATE INDEX IF NOT EXISTS product_family_observation_operations_child
ON product_family_observation_operations(child_id);
"""
