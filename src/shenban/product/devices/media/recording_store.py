import sqlite3
from datetime import UTC, datetime
from uuid import UUID, uuid5

from shenban.product.devices.media.recording_contract import CaptureView, RecordingObservation

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_device_captures (
    capture_id TEXT PRIMARY KEY,
    binding_id TEXT NOT NULL REFERENCES product_device_bindings(binding_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    device_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    binding_revision INTEGER NOT NULL,
    device_revision INTEGER NOT NULL,
    firmware_version TEXT NOT NULL,
    authority_digest TEXT NOT NULL,
    permit_id TEXT NOT NULL,
    max_capture_ms INTEGER NOT NULL,
    max_chunk_bytes INTEGER,
    reserved_until REAL NOT NULL,
    state TEXT NOT NULL CHECK(state IN
        ('reserved','starting','recording','stopping','stopped','unknown','rejected','cancelled')),
    connection TEXT NOT NULL CHECK(connection IN ('connected','disconnected','unknown')),
    revision INTEGER NOT NULL CHECK(revision>=1),
    discarded INTEGER NOT NULL DEFAULT 0 CHECK(discarded IN (0,1)),
    receipt_json TEXT,
    start_at REAL,
    start_revision INTEGER,
    start_valid_until REAL,
    capture_deadline REAL,
    audio_valid_until REAL,
    stop_at REAL,
    stop_discards INTEGER CHECK(stop_discards IN (0,1))
);
CREATE UNIQUE INDEX IF NOT EXISTS product_device_capture_active
    ON product_device_captures(binding_id) WHERE state IN ('reserved','starting','recording','stopping','unknown');
CREATE INDEX IF NOT EXISTS product_device_capture_child ON product_device_captures(child_id);
CREATE TABLE IF NOT EXISTS product_device_capture_receipts (
    binding_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL,
    capture_id TEXT NOT NULL REFERENCES product_device_captures(capture_id) ON DELETE CASCADE,
    receipt_json TEXT NOT NULL,
    PRIMARY KEY(binding_id,receipt_id)
);
CREATE TRIGGER IF NOT EXISTS product_device_capture_purge
    AFTER INSERT ON product_data_deletion_children BEGIN
    DELETE FROM product_device_captures WHERE child_id=NEW.child_id;
END;
"""

TERMINAL = ("stopped", "rejected", "cancelled")


def command_id(capture: UUID, action: str) -> UUID:
    return uuid5(capture, f"shenban-device-recording:{action}")


def instant(timestamp: float) -> datetime:
    return datetime.fromtimestamp(timestamp, UTC)


def saved_receipt(row: sqlite3.Row) -> RecordingObservation | None:
    return RecordingObservation.model_validate_json(row["receipt_json"]) if row["receipt_json"] else None


def get(conn: sqlite3.Connection, capture: UUID) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM product_device_captures WHERE capture_id=?", (str(capture),)
    ).fetchone()
    return row


def active(conn: sqlite3.Connection, binding: UUID, now: datetime) -> sqlite3.Row | None:
    conn.execute(
        "UPDATE product_device_captures SET state='cancelled',discarded=1,connection='unknown',revision=revision+1 "
        "WHERE binding_id=? AND state='reserved' AND reserved_until<=?",
        (str(binding), now.timestamp()),
    )
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM product_device_captures WHERE binding_id=? "
        "AND state IN ('reserved','starting','recording','stopping','unknown')",
        (str(binding),),
    ).fetchone()
    return row


def view(row: sqlite3.Row, now: datetime, *, include_audio: bool) -> CaptureView:
    capture = UUID(row["capture_id"])
    receipt = saved_receipt(row)
    deadline = instant(row["capture_deadline"]) if row["capture_deadline"] is not None else None
    state = row["state"]
    connection = row["connection"]
    if deadline is not None and now >= deadline and state in ("starting", "recording", "stopping"):
        state, connection = "unknown", "unknown"
    if state == "reserved" and now.timestamp() >= row["reserved_until"]:
        state, connection = "cancelled", "unknown"
    audio = None
    if (
        include_audio
        and not row["discarded"]
        and state == "stopped"
        and receipt is not None
        and receipt.audio is not None
    ):
        if receipt.audio.expires_at > now:
            audio = receipt.audio
    return CaptureView(
        capture_id=capture,
        binding_id=row["binding_id"],
        child_id=row["child_id"],
        device_id=row["device_id"],
        binding_revision=row["binding_revision"],
        revision=row["revision"],
        state=state,
        connection=connection,
        start_command_id=command_id(capture, "start"),
        stop_command_id=command_id(capture, "stop"),
        capture_deadline=deadline,
        receipt_id=receipt.receipt_id if receipt and state == receipt.state else None,
        observed_at=receipt.observed_at if receipt and state == receipt.state else None,
        discarded=bool(row["discarded"]),
        audio=audio,
    )
