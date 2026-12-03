SCHEMA = """
CREATE TABLE IF NOT EXISTS product_assessments (
    assessment_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id),
    assessment_type TEXT NOT NULL CHECK(assessment_type IN ('articulation','expression_social','reassessment')),
    scale_version_id TEXT NOT NULL,
    scale_title TEXT NOT NULL,
    scale_kind TEXT NOT NULL CHECK(scale_kind IN ('demonstration','professional')),
    scale_snapshot_json TEXT NOT NULL,
    reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 1000),
    status TEXT NOT NULL CHECK(status IN ('pending','in_progress','paused','completed','cancelled')),
    cursor TEXT,
    revision INTEGER NOT NULL CHECK(revision>=1),
    created_by TEXT NOT NULL REFERENCES identity_users(user_id),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    cancel_reason TEXT CHECK(cancel_reason IS NULL OR length(cancel_reason) BETWEEN 1 AND 1000),
    report_id TEXT,
    CHECK((status='cancelled')=(cancel_reason IS NOT NULL)),
    CHECK(report_id IS NULL OR status='completed')
);
CREATE INDEX IF NOT EXISTS product_assessments_child
ON product_assessments(child_id,org_id,created_at DESC,assessment_id DESC);
CREATE TABLE IF NOT EXISTS product_assessment_answers (
    assessment_id TEXT NOT NULL REFERENCES product_assessments(assessment_id) ON DELETE CASCADE,
    question_id TEXT NOT NULL,
    score INTEGER,
    observation TEXT NOT NULL CHECK(length(observation)<=2000),
    recording_id TEXT REFERENCES product_recordings(recording_id) ON DELETE SET NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    PRIMARY KEY(assessment_id,question_id)
);
CREATE TABLE IF NOT EXISTS product_assessment_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    org_id TEXT NOT NULL REFERENCES product_organizations(org_id),
    assessment_id TEXT NOT NULL REFERENCES product_assessments(assessment_id) ON DELETE CASCADE,
    identity_provider TEXT NOT NULL,
    identity_subject TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
CREATE INDEX IF NOT EXISTS product_assessment_operations_child ON product_assessment_operations(child_id);
"""
