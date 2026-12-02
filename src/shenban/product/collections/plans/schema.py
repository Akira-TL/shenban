from shenban.product.contents.schema import initialize as initialize_contents
from shenban.product.database import ProductSettings, connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS collection_plan_versions (
    version_id TEXT NOT NULL PRIMARY KEY,
    plan_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version > 0),
    kind TEXT NOT NULL CHECK(kind IN ('recognition','voice')),
    origin TEXT NOT NULL CHECK(origin IN ('real','synthetic')),
    published_at REAL NOT NULL,
    manifest TEXT NOT NULL,
    approval_document BLOB NOT NULL CHECK(typeof(approval_document) = 'blob' AND length(approval_document) > 0),
    UNIQUE(plan_id, version)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS collection_plan_withdrawals (
    version_id TEXT NOT NULL PRIMARY KEY REFERENCES collection_plan_versions(version_id),
    actor_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    occurred_at REAL NOT NULL
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS collection_plan_selection ON collection_plan_versions (kind, origin, plan_id, version);
CREATE TRIGGER IF NOT EXISTS collection_plan_versions_no_replace
BEFORE INSERT ON collection_plan_versions
WHEN EXISTS (
    SELECT 1 FROM collection_plan_versions
    WHERE version_id = NEW.version_id OR (plan_id = NEW.plan_id AND version = NEW.version)
)
BEGIN SELECT RAISE(ABORT, 'immutable collection plan version'); END;
CREATE TRIGGER IF NOT EXISTS collection_plan_withdrawals_no_replace
BEFORE INSERT ON collection_plan_withdrawals
WHEN EXISTS (SELECT 1 FROM collection_plan_withdrawals WHERE version_id = NEW.version_id)
BEGIN SELECT RAISE(ABORT, 'immutable collection plan withdrawal'); END;
"""


def initialize(settings: ProductSettings) -> None:
    initialize_contents(settings)
    with connect(settings) as connection:
        connection.executescript(SCHEMA)
        for table in ("collection_plan_versions", "collection_plan_withdrawals"):
            for operation in ("UPDATE", "DELETE"):
                connection.execute(
                    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation} BEFORE {operation} ON {table} "
                    "BEGIN SELECT RAISE(ABORT, 'immutable collection plan record'); END"
                )
