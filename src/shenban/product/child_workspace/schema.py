from shenban.product.database import ProductSettings, connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_child_principals (
    actor_id TEXT PRIMARY KEY REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL UNIQUE REFERENCES product_children(child_id),
    data_origin TEXT NOT NULL CHECK(data_origin IN ('synthetic','real')),
    UNIQUE(actor_id,child_id,data_origin)
);
CREATE TABLE IF NOT EXISTS product_child_sessions (
    session_id TEXT PRIMARY KEY REFERENCES identity_sessions(session_id),
    actor_id TEXT NOT NULL,
    child_id TEXT NOT NULL,
    data_origin TEXT NOT NULL,
    family_id TEXT NOT NULL REFERENCES product_families(family_id),
    guardian_id TEXT NOT NULL REFERENCES identity_users(user_id),
    guardian_provider TEXT NOT NULL,
    guardian_subject TEXT NOT NULL,
    parent_session_id TEXT NOT NULL UNIQUE REFERENCES identity_sessions(session_id),
    relationship_id TEXT NOT NULL REFERENCES guardian_children(relationship_id),
    relationship_revision INTEGER NOT NULL,
    consent_id TEXT NOT NULL REFERENCES product_consents(consent_id),
    consent_revision INTEGER NOT NULL,
    activated_at REAL NOT NULL,
    expires_at REAL NOT NULL CHECK(expires_at > activated_at),
    FOREIGN KEY(actor_id,child_id,data_origin) REFERENCES product_child_principals(actor_id,child_id,data_origin)
);
"""


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as connection:
        connection.executescript(SCHEMA)
