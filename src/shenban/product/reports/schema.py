SCHEMA = """
CREATE TABLE IF NOT EXISTS product_report_versions (
    report_version_id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL REFERENCES product_assessment_report_drafts(report_draft_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    org_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version>=1),
    revision INTEGER NOT NULL CHECK (revision>=1),
    status TEXT NOT NULL CHECK (status IN ('draft','in_review','returned','approved','signed')),
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    updated_at REAL NOT NULL,
    snapshot_json TEXT NOT NULL,
    approval_json TEXT,
    signature_json TEXT,
    CHECK (period_start <= period_end),
    CHECK ((status IN ('approved','signed')) = (approval_json IS NOT NULL)),
    CHECK ((status='signed') = (signature_json IS NOT NULL)),
    UNIQUE (report_id,version),
    UNIQUE (report_id,revision)
);
CREATE UNIQUE INDEX IF NOT EXISTS product_reports_working_version
    ON product_report_versions(report_id) WHERE status<>'signed';
CREATE INDEX IF NOT EXISTS product_reports_child_versions
    ON product_report_versions(child_id,org_id,updated_at DESC,report_version_id DESC);
CREATE TRIGGER IF NOT EXISTS product_report_signed_version_is_immutable
    BEFORE UPDATE ON product_report_versions WHEN OLD.status='signed'
    BEGIN SELECT RAISE(ABORT,'signed report is immutable'); END;
CREATE TABLE IF NOT EXISTS product_report_operations (
    actor_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    org_id TEXT NOT NULL,
    report_id TEXT NOT NULL REFERENCES product_assessment_report_drafts(report_draft_id) ON DELETE CASCADE,
    identity_provider TEXT NOT NULL,
    identity_subject TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    response_json TEXT NOT NULL,
    PRIMARY KEY (actor_id,operation_id)
);
"""
