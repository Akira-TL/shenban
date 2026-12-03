SCHEMA = """
CREATE TABLE IF NOT EXISTS ops_training_runs(
    run_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, org_id TEXT NOT NULL, creator_id TEXT NOT NULL,
    name TEXT NOT NULL, input_json TEXT NOT NULL, input_digest TEXT NOT NULL,
    train_version_id TEXT NOT NULL REFERENCES ops_dataset_versions(dataset_version_id),
    validation_version_id TEXT REFERENCES ops_dataset_versions(dataset_version_id),
    parent_run_id TEXT REFERENCES ops_training_runs(run_id),
    status TEXT NOT NULL CHECK(status IN ('pending_dispatch','queued','running','cancel_requested',
        'cancelled','failed','succeeded')),
    scheduler_health TEXT NOT NULL CHECK(scheduler_health IN ('pending','available','unknown')),
    receipt_json TEXT, observed_at REAL, cancel_operation_id TEXT,
    revision INTEGER NOT NULL CHECK(revision>0), created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ops_training_project ON ops_training_runs(project_id,created_at,run_id);
CREATE INDEX IF NOT EXISTS ops_training_train ON ops_training_runs(train_version_id);
CREATE INDEX IF NOT EXISTS ops_training_validation ON ops_training_runs(validation_version_id);
CREATE INDEX IF NOT EXISTS ops_training_active ON ops_training_runs(status,updated_at,run_id)
    WHERE status IN ('pending_dispatch','queued','running','cancel_requested');
CREATE TABLE IF NOT EXISTS ops_training_cancellations(
    run_id TEXT PRIMARY KEY REFERENCES ops_training_runs(run_id) ON DELETE CASCADE,
    reason TEXT NOT NULL CHECK(reason IN ('requested','inputs_blocked')),
    requested_at REAL NOT NULL,
    next_attempt_at REAL,
    failures INTEGER NOT NULL DEFAULT 0 CHECK(failures>=0),
    lease_id TEXT
);
CREATE INDEX IF NOT EXISTS ops_training_cancel_due ON ops_training_cancellations(next_attempt_at,run_id)
    WHERE next_attempt_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS ops_training_operations(
    actor_id TEXT NOT NULL, action TEXT NOT NULL, operation_id TEXT NOT NULL, request_digest TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES ops_training_runs(run_id), reason TEXT,
    PRIMARY KEY(actor_id,action,operation_id)
);
CREATE TABLE IF NOT EXISTS ops_training_receipts(
    run_id TEXT NOT NULL REFERENCES ops_training_runs(run_id), sequence INTEGER NOT NULL,
    receipt_json TEXT NOT NULL, received_at REAL NOT NULL, PRIMARY KEY(run_id,sequence)
);
CREATE TABLE IF NOT EXISTS ops_training_logs(
    run_id TEXT NOT NULL REFERENCES ops_training_runs(run_id), sequence INTEGER NOT NULL,
    log_json TEXT NOT NULL, PRIMARY KEY(run_id,sequence)
);
CREATE TRIGGER IF NOT EXISTS ops_training_input_immutable
    BEFORE UPDATE OF run_id,project_id,org_id,creator_id,name,input_json,input_digest,
        train_version_id,validation_version_id,parent_run_id,created_at ON ops_training_runs
    BEGIN SELECT RAISE(ABORT,'training run inputs are immutable'); END;
CREATE TRIGGER IF NOT EXISTS ops_training_receipt_immutable BEFORE UPDATE ON ops_training_receipts
    BEGIN SELECT RAISE(ABORT,'scheduler receipts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS ops_training_log_immutable BEFORE UPDATE ON ops_training_logs
    BEGIN SELECT RAISE(ABORT,'scheduler logs are immutable'); END;
"""
