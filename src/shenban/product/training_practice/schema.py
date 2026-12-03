import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_training_sessions (
    training_session_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    task_instance_id TEXT REFERENCES product_training_task_instances(task_instance_id) ON DELETE CASCADE,
    content_version_id TEXT NOT NULL,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    started_at REAL NOT NULL,
    active_intervals TEXT NOT NULL DEFAULT '[]',
    effective_duration_ms INTEGER NOT NULL DEFAULT 0 CHECK(effective_duration_ms>=0),
    ended_at REAL,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','completed','cancelled')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1),
    CHECK((status='active')=(ended_at IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS product_training_sessions_open
ON product_training_sessions(child_id,COALESCE(task_instance_id,''),content_version_id) WHERE status='active';
CREATE INDEX IF NOT EXISTS product_training_sessions_child ON product_training_sessions(child_id);
CREATE INDEX IF NOT EXISTS product_training_sessions_task ON product_training_sessions(task_instance_id);
CREATE TABLE IF NOT EXISTS product_training_session_starts (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    training_session_id TEXT NOT NULL
        REFERENCES product_training_sessions(training_session_id) ON DELETE CASCADE,
    request_digest TEXT NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
CREATE INDEX IF NOT EXISTS product_training_session_starts_session
ON product_training_session_starts(training_session_id);
CREATE TABLE IF NOT EXISTS product_training_attempts (
    attempt_id TEXT PRIMARY KEY,
    training_session_id TEXT NOT NULL REFERENCES product_training_sessions(training_session_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    recording_id TEXT UNIQUE REFERENCES product_recordings(recording_id) ON DELETE SET NULL,
    failed_recording_job_id TEXT REFERENCES recording_processing_jobs(job_id) ON DELETE SET NULL,
    answer TEXT,
    request_digest TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('valid','unscored','invalid','skipped')),
    reasons TEXT NOT NULL,
    active_intervals TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS product_training_attempts_session ON product_training_attempts(training_session_id);
CREATE TABLE IF NOT EXISTS product_training_sentence_attempts (
    attempt_id TEXT PRIMARY KEY REFERENCES product_training_attempts(attempt_id) ON DELETE CASCADE,
    word_block_ids TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS product_training_limits (
    child_id TEXT PRIMARY KEY REFERENCES product_children(child_id) ON DELETE CASCADE,
    max_minutes INTEGER CHECK(max_minutes IS NULL OR max_minutes BETWEEN 1 AND 60),
    revision INTEGER NOT NULL CHECK(revision>=1)
);
"""


def erase_child_training(conn: sqlite3.Connection, child: str) -> None:
    exists = conn.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_training_sessions'"
    ).fetchone()
    if exists is not None:
        conn.execute("DELETE FROM main.product_training_sessions WHERE child_id=?", (child,))
    limit_table = conn.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_training_limits'"
    ).fetchone()
    if limit_table is not None:
        conn.execute("DELETE FROM main.product_training_limits WHERE child_id=?", (child,))
