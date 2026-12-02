SCHEMA = """
CREATE TABLE IF NOT EXISTS product_training_task_instances (
    task_instance_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL,
    plan_version_id TEXT NOT NULL REFERENCES product_plan_versions(plan_version_id) ON DELETE CASCADE,
    plan_task_id TEXT NOT NULL,
    delivery_id TEXT NOT NULL,
    scheduled_date TEXT NOT NULL,
    effective_on TEXT NOT NULL CHECK(effective_on<=scheduled_date),
    status TEXT NOT NULL DEFAULT 'scheduled'
        CHECK(status IN ('scheduled','in_progress','completed','withdrawn','expired')),
    completion_event_id TEXT,
    name TEXT NOT NULL,
    content_version_id TEXT NOT NULL,
    minutes_per_day INTEGER NOT NULL CHECK(minutes_per_day BETWEEN 1 AND 60),
    completion_policy_id TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1),
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(plan_version_id,plan_task_id,scheduled_date)
);
CREATE INDEX IF NOT EXISTS product_training_task_instances_day
ON product_training_task_instances(child_id,scheduled_date,status);
"""
