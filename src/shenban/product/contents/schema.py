from shenban.product.database import ProductSettings, connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS content_versions (
    version_id TEXT PRIMARY KEY, content_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version > 0),
    origin TEXT NOT NULL CHECK(origin IN ('real','synthetic')), type TEXT NOT NULL, locale TEXT NOT NULL,
    category TEXT NOT NULL, age_band TEXT NOT NULL, created_at REAL NOT NULL, digest TEXT NOT NULL,
    snapshot TEXT NOT NULL, UNIQUE(content_id, version)
);
CREATE TABLE IF NOT EXISTS content_asset_ids (
    asset_id TEXT PRIMARY KEY, digest TEXT NOT NULL, mime TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS content_publications (
    sequence INTEGER PRIMARY KEY, version_id TEXT NOT NULL UNIQUE REFERENCES content_versions(version_id),
    published_at REAL NOT NULL, valid_from REAL NOT NULL, expires_at REAL, entry TEXT NOT NULL,
    approval TEXT NOT NULL, license_document BLOB NOT NULL, review_document BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS content_withdrawals (
    version_id TEXT PRIMARY KEY REFERENCES content_publications(version_id),
    actor_id TEXT NOT NULL, reason TEXT NOT NULL, occurred_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS content_selection ON content_versions(type, locale, category, age_band);
CREATE INDEX IF NOT EXISTS content_sort ON content_publications(published_at DESC, version_id DESC);
"""


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as connection:
        connection.executescript(SCHEMA)
        for table in ("content_versions", "content_asset_ids", "content_publications", "content_withdrawals"):
            for action in ("UPDATE", "DELETE"):
                connection.execute(
                    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{action} BEFORE {action} ON {table} "
                    "BEGIN SELECT RAISE(ABORT, 'immutable content record'); END"
                )
