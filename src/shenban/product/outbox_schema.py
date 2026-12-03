OUTBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS product_outbox (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    child_id TEXT,
    resource_version INTEGER NOT NULL,
    occurred_at REAL NOT NULL,
    payload_json TEXT NOT NULL,
    delivered_at REAL,
    UNIQUE(event_type, resource_id, resource_version)
);
"""
