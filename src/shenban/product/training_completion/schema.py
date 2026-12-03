SCHEMA = """
CREATE TABLE IF NOT EXISTS product_training_completions (
    completion_event_id TEXT PRIMARY KEY,
    training_session_id TEXT NOT NULL UNIQUE
        REFERENCES product_training_sessions(training_session_id) ON DELETE CASCADE,
    task_instance_id TEXT UNIQUE REFERENCES product_training_task_instances(task_instance_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    completed_on TEXT NOT NULL,
    ended_at REAL NOT NULL,
    receipt_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS product_training_completions_day ON product_training_completions(child_id,completed_on);
CREATE INDEX IF NOT EXISTS product_training_completions_recent ON product_training_completions(child_id,ended_at);
CREATE TABLE IF NOT EXISTS product_training_completion_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    completion_event_id TEXT NOT NULL REFERENCES product_training_completions(completion_event_id) ON DELETE CASCADE,
    request_digest TEXT NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
CREATE INDEX IF NOT EXISTS product_training_completion_operations_event
ON product_training_completion_operations(completion_event_id);
"""
