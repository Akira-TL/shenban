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

GUARDIAN_EVENT_BINDINGS = """
JOIN product_children c ON c.child_id=o.child_id
JOIN product_families f ON f.family_id=c.owner_family_id
JOIN guardian_children g ON g.child_id=c.child_id AND g.guardian_id=f.primary_guardian_id
    AND g.role='primary' AND g.status='verified' AND g.verified_at<=o.occurred_at AND g.updated_at<=o.occurred_at
JOIN product_consent_current s ON s.child_id=c.child_id AND s.guardian_id=f.primary_guardian_id
    AND s.purpose='service' AND s.updated_at<=o.occurred_at
JOIN product_consents p ON p.consent_id=s.consent_id AND p.child_id=c.child_id
    AND p.guardian_id=f.primary_guardian_id AND p.data_origin=c.data_origin AND p.purpose='service'
    AND p.granted_at<=o.occurred_at AND (p.revoked_at IS NULL OR p.revoked_at>o.occurred_at)
    AND (p.expires_at IS NULL OR p.expires_at>o.occurred_at)
"""

RELIABLE_DELIVERY_SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS product_notification_targets (
    event_id TEXT PRIMARY KEY REFERENCES product_outbox(event_id) ON DELETE CASCADE,
    recipient_id TEXT NOT NULL REFERENCES identity_users(user_id) ON DELETE CASCADE,
    org_id TEXT,
    membership_id TEXT,
    membership_revision INTEGER,
    relationship_id TEXT NOT NULL,
    consent_id TEXT NOT NULL,
    CHECK ((org_id IS NULL)=(membership_id IS NULL)),
    CHECK ((membership_id IS NULL)=(membership_revision IS NULL))
);
CREATE INDEX IF NOT EXISTS product_notification_targets_recipient
    ON product_notification_targets(recipient_id,org_id,event_id);
CREATE TABLE IF NOT EXISTS product_notification_target_grants (
    event_id TEXT NOT NULL REFERENCES product_notification_targets(event_id) ON DELETE CASCADE,
    grant_id TEXT NOT NULL,
    grant_version INTEGER NOT NULL,
    PRIMARY KEY(event_id,grant_id)
);
CREATE TABLE IF NOT EXISTS product_notification_failures (
    event_id TEXT PRIMARY KEY REFERENCES product_outbox(event_id) ON DELETE CASCADE,
    attempts INTEGER NOT NULL CHECK(attempts>=1),
    cycle_attempts INTEGER NOT NULL CHECK(cycle_attempts>=0),
    reason_code TEXT NOT NULL,
    last_failed_at REAL NOT NULL,
    next_attempt_at REAL NOT NULL,
    dead_at REAL,
    revision INTEGER NOT NULL CHECK(revision>=1)
);
CREATE INDEX IF NOT EXISTS product_notification_dead_letters
    ON product_notification_failures(dead_at,event_id) WHERE dead_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS product_notification_replays (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id) ON DELETE CASCADE,
    operation_id TEXT NOT NULL,
    event_id TEXT NOT NULL REFERENCES product_outbox(event_id) ON DELETE CASCADE,
    request_digest TEXT NOT NULL,
    queued_at REAL NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
CREATE INDEX IF NOT EXISTS product_notification_replays_event_revision
    ON product_notification_replays(event_id,revision);
CREATE TABLE IF NOT EXISTS product_notification_client_receipts (
    notification_id TEXT PRIMARY KEY REFERENCES product_notifications(notification_id) ON DELETE CASCADE,
    received_at_us INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS product_supported_outbox_pending ON product_outbox(event_type,occurred_at,event_id)
    WHERE delivered_at IS NULL AND event_type IN ('plan.published','report.signed','collaboration.assigned');
CREATE INDEX IF NOT EXISTS product_plan_withdrawn_outbox_pending ON product_outbox(occurred_at,event_id)
    WHERE delivered_at IS NULL AND event_type='plan.withdrawn';
CREATE INDEX IF NOT EXISTS product_plan_derived_outbox_pending ON product_outbox(occurred_at,event_id)
    WHERE delivered_at IS NULL AND event_type='plan.derived';

CREATE VIEW IF NOT EXISTS product_notification_target_candidates AS
SELECT o.event_id,
       CASE WHEN o.event_type='collaboration.assigned' THEN m.user_id ELSE f.primary_guardian_id END AS recipient_id,
       m.org_id,m.membership_id,m.revision AS membership_revision,g.relationship_id,p.consent_id
FROM product_outbox o
"""
    + GUARDIAN_EVENT_BINDINGS
    + """
LEFT JOIN product_memberships m ON o.event_type='collaboration.assigned'
    AND m.org_id=json_extract(CASE WHEN json_valid(o.payload_json) THEN o.payload_json ELSE '{}' END,'$.orgId')
    AND m.user_id=json_extract(CASE WHEN json_valid(o.payload_json) THEN o.payload_json ELSE '{}' END,'$.ownerId')
    AND m.status='active' AND m.activated_at<=o.occurred_at AND m.expires_at>o.occurred_at
    AND m.updated_at<=o.occurred_at
WHERE o.event_type IN ('plan.published','report.signed','collaboration.assigned')
    AND c.status='active'
    AND NOT EXISTS (SELECT 1 FROM product_data_deletion_children d WHERE d.child_id=c.child_id)
    AND (o.event_type<>'collaboration.assigned' OR m.membership_id IS NOT NULL);
CREATE TRIGGER IF NOT EXISTS product_notification_pinned_grants
AFTER INSERT ON product_notification_targets WHEN NEW.org_id IS NOT NULL
BEGIN
    INSERT INTO product_notification_target_grants(event_id,grant_id,grant_version)
    SELECT NEW.event_id,g.grant_id,g.grant_version FROM product_outbox o
    JOIN product_grants g ON g.child_id=o.child_id AND g.status='active' AND g.updated_at<=o.occurred_at
    WHERE o.event_id=NEW.event_id AND ((g.subject_type='organization' AND g.subject_id=NEW.org_id)
        OR (g.subject_type='person' AND g.subject_id=NEW.recipient_id));
END;
CREATE TRIGGER IF NOT EXISTS product_notification_pin_target
AFTER INSERT ON product_outbox WHEN NEW.event_type IN ('plan.published','report.signed','collaboration.assigned')
BEGIN
    INSERT INTO product_notification_targets SELECT * FROM product_notification_target_candidates
    WHERE event_id=NEW.event_id;
END;
CREATE TRIGGER IF NOT EXISTS product_notification_target_immutable
BEFORE UPDATE ON product_notification_targets
BEGIN
    SELECT RAISE(ABORT,'notification recipient is immutable');
END;
INSERT OR IGNORE INTO product_notification_targets SELECT * FROM product_notification_target_candidates;
"""
)
