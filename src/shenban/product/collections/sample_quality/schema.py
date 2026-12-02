import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS collection_quality_policy_versions (
    policy_ref TEXT NOT NULL,
    version TEXT NOT NULL,
    manifest TEXT NOT NULL,
    approval_document BLOB NOT NULL CHECK(typeof(approval_document) = 'blob' AND length(approval_document) > 0),
    published_at TEXT NOT NULL,
    PRIMARY KEY (policy_ref, version)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS collection_quality_policy_withdrawals (
    policy_ref TEXT NOT NULL,
    version TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    withdrawn_at TEXT NOT NULL,
    PRIMARY KEY (policy_ref, version),
    FOREIGN KEY (policy_ref, version) REFERENCES collection_quality_policy_versions(policy_ref, version)
) WITHOUT ROWID;
"""


def begin_publication(connection: sqlite3.Connection) -> None:
    connection.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
    for table in ("collection_quality_policy_versions", "collection_quality_policy_withdrawals"):
        for event in ("UPDATE", "DELETE"):
            connection.execute(
                f"CREATE TRIGGER IF NOT EXISTS {table}_no_{event.lower()} BEFORE {event} ON {table} "
                "BEGIN SELECT RAISE(ABORT, 'immutable recording quality policy'); END"
            )
        connection.execute(
            f"CREATE TRIGGER IF NOT EXISTS {table}_no_replace BEFORE INSERT ON {table} "
            f"WHEN EXISTS (SELECT 1 FROM {table} WHERE policy_ref=NEW.policy_ref AND version=NEW.version) "
            "BEGIN SELECT RAISE(ABORT, 'immutable recording quality policy'); END"
        )
