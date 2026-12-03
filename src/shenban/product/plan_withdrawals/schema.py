SCHEMA = """
CREATE TABLE IF NOT EXISTS product_plan_withdrawals (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    withdrawal_id TEXT NOT NULL UNIQUE,
    plan_version_id TEXT NOT NULL REFERENCES product_plan_versions(plan_version_id) ON DELETE CASCADE,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    permit_json TEXT NOT NULL,
    expected_revision INTEGER NOT NULL CHECK(expected_revision>=1),
    effective_at REAL NOT NULL,
    effective_on TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','succeeded','failed')),
    created_at REAL NOT NULL,
    finished_at REAL,
    withdrawn_count INTEGER CHECK(withdrawn_count>=0),
    failure_code TEXT CHECK(failure_code IN ('AUTHORITY_CHANGED','WITHDRAWAL_FAILED')),
    UNIQUE(actor_id,operation_id),
    CHECK((status='queued')=(finished_at IS NULL)),
    CHECK((status='succeeded')=(withdrawn_count IS NOT NULL)),
    CHECK((status='failed')=(failure_code IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS product_plan_withdrawals_current ON product_plan_withdrawals(plan_version_id)
WHERE status IN ('queued','succeeded');
CREATE INDEX IF NOT EXISTS product_plan_withdrawals_version ON product_plan_withdrawals(plan_version_id,sequence);
CREATE INDEX IF NOT EXISTS product_plan_withdrawals_due ON product_plan_withdrawals(effective_at,sequence)
WHERE status='queued';
CREATE TABLE IF NOT EXISTS product_plan_withdrawal_batch_scopes (
    withdrawal_id TEXT PRIMARY KEY REFERENCES product_plan_withdrawals(withdrawal_id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    group_id TEXT
);
CREATE TRIGGER IF NOT EXISTS product_plan_withdrawal_erase_event
AFTER DELETE ON product_plan_withdrawals
BEGIN
    DELETE FROM product_outbox WHERE event_type='plan.withdrawn' AND resource_id=OLD.plan_version_id
    AND json_extract(CASE WHEN json_valid(payload_json) THEN payload_json ELSE '{}' END,'$.withdrawalId')
        =OLD.withdrawal_id;
END;
"""
