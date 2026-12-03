SCHEMA = """
CREATE TABLE IF NOT EXISTS ops_dataset_speaker_policy(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), key_guard TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ops_dataset_snapshots(
    snapshot_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, org_id TEXT NOT NULL,
    project_approval_ref TEXT NOT NULL, actor_id TEXT NOT NULL, manifest_hash TEXT NOT NULL,
    sample_count INTEGER NOT NULL CHECK(sample_count>0), valid_until REAL NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ops_dataset_samples(
    snapshot_id TEXT NOT NULL REFERENCES ops_dataset_snapshots(snapshot_id),
    sample_id TEXT NOT NULL, child_id TEXT NOT NULL, recording_id TEXT NOT NULL,
    annotation_id TEXT NOT NULL, model_consent_id TEXT NOT NULL, grant_id TEXT NOT NULL,
    speaker_key TEXT NOT NULL, recording_sha256 TEXT NOT NULL, evidence_json TEXT NOT NULL,
    PRIMARY KEY(snapshot_id,sample_id), UNIQUE(snapshot_id,recording_id), UNIQUE(snapshot_id,recording_sha256)
);
CREATE INDEX IF NOT EXISTS ops_samples_child ON ops_dataset_samples(child_id);
CREATE INDEX IF NOT EXISTS ops_samples_recording ON ops_dataset_samples(recording_id);
CREATE INDEX IF NOT EXISTS ops_samples_grant ON ops_dataset_samples(grant_id);
CREATE INDEX IF NOT EXISTS ops_samples_annotation ON ops_dataset_samples(annotation_id);
CREATE INDEX IF NOT EXISTS ops_samples_speaker ON ops_dataset_samples(speaker_key);
CREATE INDEX IF NOT EXISTS ops_samples_audio ON ops_dataset_samples(recording_sha256);
CREATE TABLE IF NOT EXISTS ops_dataset_versions(
    dataset_version_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL,
    project_id TEXT NOT NULL, org_id TEXT NOT NULL, name TEXT NOT NULL,
    split TEXT NOT NULL CHECK(split IN ('train','validation','test')),
    snapshot_id TEXT NOT NULL UNIQUE REFERENCES ops_dataset_snapshots(snapshot_id),
    derived_from_version_id TEXT REFERENCES ops_dataset_versions(dataset_version_id),
    creator_id TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','in_review','approved','frozen')),
    revision INTEGER NOT NULL CHECK(revision>0),
    reviewer_id TEXT, approved_at REAL, frozen_at REAL, isolation_report_id TEXT
);
CREATE INDEX IF NOT EXISTS ops_dataset_project_list
    ON ops_dataset_versions(project_id,created_at,dataset_version_id);
CREATE TABLE IF NOT EXISTS ops_dataset_review_history(
    dataset_version_id TEXT NOT NULL REFERENCES ops_dataset_versions(dataset_version_id),
    revision INTEGER NOT NULL, actor_id TEXT NOT NULL, decision TEXT NOT NULL, reason TEXT, occurred_at REAL NOT NULL,
    PRIMARY KEY(dataset_version_id,revision)
);
CREATE TABLE IF NOT EXISTS ops_dataset_isolation(
    report_id TEXT PRIMARY KEY,
    dataset_version_id TEXT NOT NULL REFERENCES ops_dataset_versions(dataset_version_id),
    manifest_hash TEXT NOT NULL, split TEXT NOT NULL,
    passed INTEGER NOT NULL CHECK(passed IN (0,1)), checked_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ops_dataset_isolation_manifest
    ON ops_dataset_isolation(dataset_version_id,manifest_hash,split);
CREATE TABLE IF NOT EXISTS ops_dataset_isolation_bindings(
    check_sequence INTEGER PRIMARY KEY,
    report_id TEXT NOT NULL UNIQUE REFERENCES ops_dataset_isolation(report_id) ON DELETE CASCADE,
    approved_revision INTEGER NOT NULL CHECK(approved_revision>0)
);
CREATE TABLE IF NOT EXISTS ops_dataset_blocks(
    dataset_version_id TEXT PRIMARY KEY REFERENCES ops_dataset_versions(dataset_version_id),
    reason_code TEXT NOT NULL, reason TEXT, blocked_at REAL NOT NULL, actor_id TEXT
);
CREATE TABLE IF NOT EXISTS ops_dataset_operations(
    actor_id TEXT NOT NULL, action TEXT NOT NULL, operation_id TEXT NOT NULL,
    digest TEXT NOT NULL, result_id TEXT NOT NULL, PRIMARY KEY(actor_id,action,operation_id)
);
CREATE INDEX IF NOT EXISTS ops_dataset_isolation_operations
    ON ops_dataset_operations(result_id,digest) WHERE action='isolation';
CREATE VIEW IF NOT EXISTS ops_dataset_sources AS
    SELECT v.dataset_version_id,s.* FROM ops_dataset_versions v JOIN ops_dataset_samples s USING(snapshot_id);
CREATE TRIGGER IF NOT EXISTS ops_dataset_frozen_version
    BEFORE UPDATE ON ops_dataset_versions WHEN OLD.status='frozen'
    BEGIN SELECT RAISE(ABORT,'frozen dataset versions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_fixed_definition
    BEFORE UPDATE OF dataset_version_id,dataset_id,project_id,org_id,name,split,snapshot_id,
        derived_from_version_id,creator_id,created_at ON ops_dataset_versions
    BEGIN SELECT RAISE(ABORT,'dataset definitions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_fixed_snapshot BEFORE UPDATE ON ops_dataset_snapshots
    BEGIN SELECT RAISE(ABORT,'consent snapshots are immutable'); END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_fixed_sample BEFORE UPDATE ON ops_dataset_samples
    BEGIN SELECT RAISE(ABORT,'manifest entries are immutable'); END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_sealed_sample BEFORE INSERT ON ops_dataset_samples
    WHEN EXISTS (SELECT 1 FROM ops_dataset_versions WHERE snapshot_id=NEW.snapshot_id)
    BEGIN SELECT RAISE(ABORT,'a bound manifest cannot receive new entries'); END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_fixed_isolation BEFORE UPDATE ON ops_dataset_isolation
    BEGIN SELECT RAISE(ABORT,'isolation reports are immutable'); END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_fixed_isolation_binding BEFORE UPDATE ON ops_dataset_isolation_bindings
    BEGIN SELECT RAISE(ABORT,'isolation bindings are immutable'); END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_consent_revoked AFTER UPDATE OF revoked_at ON product_consents
    WHEN OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL
    BEGIN
        INSERT OR IGNORE INTO ops_dataset_blocks(dataset_version_id,reason_code,blocked_at)
        SELECT DISTINCT s.dataset_version_id,'CONSENT_CHANGED',NEW.revoked_at
        FROM ops_dataset_sources s WHERE EXISTS (
            SELECT 1 FROM json_each(s.evidence_json,'$.consentIds') WHERE value=NEW.consent_id
        );
    END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_consent_replaced AFTER UPDATE OF consent_id ON product_consent_current
    WHEN OLD.consent_id<>NEW.consent_id
    BEGIN
        INSERT OR IGNORE INTO ops_dataset_blocks(dataset_version_id,reason_code,blocked_at)
        SELECT DISTINCT s.dataset_version_id,'CONSENT_CHANGED',NEW.updated_at
        FROM ops_dataset_sources s WHERE EXISTS (
            SELECT 1 FROM json_each(s.evidence_json,'$.consentIds') WHERE value=OLD.consent_id
        );
    END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_grant_changed AFTER UPDATE OF grant_version,status ON product_grants
    WHEN OLD.grant_version<>NEW.grant_version OR (OLD.status='active' AND NEW.status<>'active')
    BEGIN
        INSERT OR IGNORE INTO ops_dataset_blocks(dataset_version_id,reason_code,blocked_at)
        SELECT DISTINCT dataset_version_id,'GRANT_CHANGED',NEW.updated_at
        FROM ops_dataset_sources WHERE grant_id=NEW.grant_id;
    END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_recording_deleted AFTER UPDATE OF status ON product_recordings
    WHEN NEW.status='deleted' AND OLD.status<>'deleted'
    BEGIN
        INSERT OR IGNORE INTO ops_dataset_blocks(dataset_version_id,reason_code,blocked_at)
        SELECT DISTINCT dataset_version_id,'SOURCE_ERASED',COALESCE(NEW.deleted_at,unixepoch('now'))
        FROM ops_dataset_sources WHERE recording_id=NEW.recording_id;
        DELETE FROM ops_dataset_samples WHERE recording_id=NEW.recording_id;
    END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_recording_requested AFTER INSERT ON product_data_deletion_recordings
    BEGIN
        INSERT OR IGNORE INTO ops_dataset_blocks(dataset_version_id,reason_code,blocked_at)
        SELECT DISTINCT dataset_version_id,'SOURCE_ERASED',unixepoch('now')
        FROM ops_dataset_sources WHERE recording_id=NEW.recording_id;
        DELETE FROM ops_dataset_samples WHERE recording_id=NEW.recording_id;
    END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_sample_requested AFTER INSERT ON product_data_deletion_samples
    BEGIN
        INSERT OR IGNORE INTO ops_dataset_blocks(dataset_version_id,reason_code,blocked_at)
        SELECT DISTINCT dataset_version_id,'SOURCE_ERASED',unixepoch('now')
        FROM ops_dataset_sources WHERE sample_id=NEW.sample_id;
        DELETE FROM ops_dataset_samples WHERE sample_id=NEW.sample_id;
    END;
CREATE TRIGGER IF NOT EXISTS ops_dataset_child_requested AFTER INSERT ON product_data_deletion_children
    BEGIN
        INSERT OR IGNORE INTO ops_dataset_blocks(dataset_version_id,reason_code,blocked_at)
        SELECT DISTINCT dataset_version_id,'SOURCE_ERASED',unixepoch('now')
        FROM ops_dataset_sources WHERE child_id=NEW.child_id;
        DELETE FROM ops_dataset_samples WHERE child_id=NEW.child_id;
    END;
"""
