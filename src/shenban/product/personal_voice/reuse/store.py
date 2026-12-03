import sqlite3
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.personal_voice.reuse.models import ReusedSample

OPERATION_TOMBSTONES = """
CREATE TABLE IF NOT EXISTS product_voice_reuse_operation_tombstones (
    actor_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
) WITHOUT ROWID;
"""

SCHEMA = (
    OPERATION_TOMBSTONES
    + """
CREATE TABLE IF NOT EXISTS product_voice_sample_reuses (
    reuse_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL,
    collection_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    source_sample_id TEXT NOT NULL,
    recording_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('active','rejected','removed','replaced')),
    snapshot_json TEXT NOT NULL,
    updated_at REAL NOT NULL,
    replaced_by_sample_id TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS product_voice_reuse_active_item
ON product_voice_sample_reuses(collection_id,item_id) WHERE state='active';
CREATE UNIQUE INDEX IF NOT EXISTS product_voice_reuse_active_recording
ON product_voice_sample_reuses(collection_id,recording_id) WHERE state='active';
CREATE TABLE IF NOT EXISTS product_voice_reuse_operations (
    actor_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    child_id TEXT NOT NULL,
    collection_id TEXT NOT NULL,
    reuse_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
CREATE INDEX IF NOT EXISTS product_voice_reuse_operations_child ON product_voice_reuse_operations(child_id);
CREATE TRIGGER IF NOT EXISTS product_voice_reuse_replace_on_confirm
AFTER INSERT ON product_collection_confirmed_items
BEGIN
    UPDATE product_voice_sample_reuses SET state='replaced',replaced_by_sample_id=NEW.sample_id
    WHERE collection_id=NEW.collection_id AND item_id=NEW.item_id AND state='active';
END;
CREATE TRIGGER IF NOT EXISTS product_voice_reuse_replace_on_update
AFTER UPDATE OF sample_id ON product_collection_confirmed_items
WHEN OLD.sample_id!=NEW.sample_id
BEGIN
    UPDATE product_voice_sample_reuses SET state='replaced',replaced_by_sample_id=NEW.sample_id
    WHERE collection_id=NEW.collection_id AND item_id=NEW.item_id AND state='active';
END;
"""
)


def tombstone_operations(connection: sqlite3.Connection, keys: tuple[tuple[UUID, UUID], ...]) -> None:
    if not keys:
        return
    connection.execute(OPERATION_TOMBSTONES)
    connection.executemany(
        "INSERT OR IGNORE INTO product_voice_reuse_operation_tombstones(actor_id,operation_id) VALUES (?,?)",
        ((str(actor), str(operation)) for actor, operation in keys),
    )


def require_operation(connection: sqlite3.Connection, actor: str, operation: UUID) -> None:
    if connection.execute(
        "SELECT 1 FROM product_voice_reuse_operation_tombstones WHERE actor_id=? AND operation_id=?",
        (actor, str(operation)),
    ).fetchone():
        raise ProductError(404, "RESOURCE_NOT_FOUND", "本次声线复用操作已进入资料处置")


def active(connection: sqlite3.Connection, collection: UUID) -> tuple[ReusedSample, ...]:
    rows = connection.execute(
        "SELECT snapshot_json FROM product_voice_sample_reuses "
        "WHERE collection_id=? AND state='active' ORDER BY item_id",
        (str(collection),),
    )
    return tuple(ReusedSample.model_validate_json(row[0]) for row in rows)


def find(connection: sqlite3.Connection, reuse_id: UUID) -> ReusedSample | None:
    row = connection.execute(
        "SELECT snapshot_json FROM product_voice_sample_reuses WHERE reuse_id=? AND state='active'",
        (str(reuse_id),),
    ).fetchone()
    return ReusedSample.model_validate_json(row[0]) if row is not None else None
