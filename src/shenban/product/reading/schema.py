SCHEMA = """
CREATE TABLE IF NOT EXISTS book_reading_progress (
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    book_version_id TEXT NOT NULL REFERENCES content_versions(version_id),
    page_index INTEGER NOT NULL CHECK(page_index >= 0), page_count INTEGER NOT NULL CHECK(page_count > page_index),
    revision INTEGER NOT NULL CHECK(revision > 0), created_at REAL NOT NULL, updated_at REAL NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_users(user_id), PRIMARY KEY(child_id,book_version_id)
);
CREATE TABLE IF NOT EXISTS book_reading_drafts (
    child_id TEXT NOT NULL, book_version_id TEXT NOT NULL, page_id TEXT NOT NULL, page_index INTEGER NOT NULL,
    tool TEXT NOT NULL CHECK(tool IN ('readAlong','question','expression','creation')), text TEXT NOT NULL,
    PRIMARY KEY(child_id,book_version_id,page_id,tool),
    FOREIGN KEY(child_id,book_version_id) REFERENCES book_reading_progress(child_id,book_version_id)
);
CREATE TABLE IF NOT EXISTS book_reading_saves (
    actor_id TEXT NOT NULL, operation_id TEXT NOT NULL, child_id TEXT NOT NULL, book_version_id TEXT NOT NULL,
    body_digest TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(actor_id,operation_id),
    FOREIGN KEY(child_id,book_version_id) REFERENCES book_reading_progress(child_id,book_version_id)
);
CREATE INDEX IF NOT EXISTS book_reading_shelf_order
ON book_reading_progress(child_id,updated_at DESC,book_version_id DESC);
"""
