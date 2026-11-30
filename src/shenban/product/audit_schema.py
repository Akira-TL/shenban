from shenban.product.errors import ApiModel

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_audit_events (
    audit_id TEXT PRIMARY KEY,
    actor_id TEXT NOT NULL,
    org_id TEXT,
    child_id TEXT,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    action TEXT NOT NULL,
    diff TEXT NOT NULL,
    purpose TEXT,
    request_id TEXT NOT NULL,
    server_time REAL NOT NULL,
    result TEXT NOT NULL
);
"""


class AuditDiff(ApiModel):
    fields: tuple[str, ...]
    revision: int
