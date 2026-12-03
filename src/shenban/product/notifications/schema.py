SCHEMA = """
CREATE TABLE IF NOT EXISTS product_plan_deliveries (
    delivery_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE REFERENCES product_outbox(event_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    plan_version_id TEXT NOT NULL UNIQUE REFERENCES product_plan_versions(plan_version_id) ON DELETE CASCADE,
    version INTEGER NOT NULL CHECK(version>=1),
    effective_on TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','delivered','acknowledged','failed')),
    attempts INTEGER NOT NULL CHECK(attempts>=0),
    next_attempt_at REAL,
    delivered_at REAL,
    acknowledged_at REAL,
    acknowledged_by TEXT REFERENCES identity_users(user_id),
    CHECK((state IN ('pending','failed')) = (next_attempt_at IS NOT NULL)),
    CHECK((state IN ('delivered','acknowledged')) = (delivered_at IS NOT NULL)),
    CHECK((state='acknowledged') = (acknowledged_at IS NOT NULL)),
    CHECK((state='acknowledged') = (acknowledged_by IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS product_plan_deliveries_due ON product_plan_deliveries(next_attempt_at,delivery_id)
WHERE next_attempt_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS product_notifications (
    created_at_us INTEGER PRIMARY KEY AUTOINCREMENT,
    notification_id TEXT NOT NULL UNIQUE,
    recipient_id TEXT NOT NULL REFERENCES identity_users(user_id) ON DELETE CASCADE,
    event_id TEXT NOT NULL REFERENCES product_outbox(event_id) ON DELETE CASCADE,
    read_at_us INTEGER,
    UNIQUE(recipient_id,event_id),
    CHECK(read_at_us IS NULL OR read_at_us>=created_at_us)
);
CREATE INDEX IF NOT EXISTS product_notifications_recipient ON product_notifications(recipient_id,created_at_us DESC);
CREATE INDEX IF NOT EXISTS product_notifications_event ON product_notifications(event_id);
CREATE TABLE IF NOT EXISTS product_report_notification_retries (
    event_id TEXT PRIMARY KEY REFERENCES product_outbox(event_id) ON DELETE CASCADE,
    attempts INTEGER NOT NULL CHECK(attempts>=1),
    next_attempt_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS product_report_outbox_pending ON product_outbox(occurred_at,event_id)
WHERE event_type='report.signed' AND delivered_at IS NULL;
CREATE TRIGGER IF NOT EXISTS product_plan_delivery_erase_event
AFTER DELETE ON product_plan_deliveries
BEGIN
    DELETE FROM product_outbox WHERE event_id=OLD.event_id AND event_type='plan.published'
    AND resource_id=OLD.plan_version_id AND child_id=OLD.child_id AND resource_version=OLD.version;
END;
"""
