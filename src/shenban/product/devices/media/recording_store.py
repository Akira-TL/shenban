import sqlite3
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

from shenban.product.devices.media.recording_contract import CaptureView, RecordingObservation, WavManifest
from shenban.product.errors import ProductError
from shenban.product.identity.store import secret_digest

if TYPE_CHECKING:
    from shenban.product.database import ProductSettings
    from shenban.product.identity.models import IdentityView
    from shenban.product.recording_uploads.models import UploadBinding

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
CREATE INDEX IF NOT EXISTS product_device_capture_device_state ON product_device_captures(device_id,state);
CREATE INDEX IF NOT EXISTS product_device_capture_child ON product_device_captures(child_id);
CREATE TABLE IF NOT EXISTS product_device_capture_consents (
    capture_id TEXT PRIMARY KEY REFERENCES product_device_captures(capture_id) ON DELETE CASCADE,
    consent_id TEXT NOT NULL,
    guardian_id TEXT NOT NULL,
    family_id TEXT NOT NULL,
    data_origin TEXT NOT NULL CHECK(data_origin IN ('synthetic','real'))
);
CREATE INDEX IF NOT EXISTS product_device_capture_original_consent
    ON product_device_capture_consents(consent_id,guardian_id);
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


def bind_consent(conn: sqlite3.Connection, capture: UUID, scope: "UploadBinding") -> None:
    consent = next(item.consent_id for item in scope.consent_bindings if item.purpose == "service")
    values = (consent, scope.guardian_id, scope.family_id, scope.data_origin)
    conn.execute(
        "INSERT INTO product_device_capture_consents (capture_id,consent_id,guardian_id,family_id,data_origin) "
        "VALUES (?,?,?,?,?) ON CONFLICT(capture_id) DO NOTHING",
        (str(capture), *values),
    )
    saved = conn.execute(
        "SELECT consent_id,guardian_id,family_id,data_origin FROM product_device_capture_consents WHERE capture_id=?",
        (str(capture),),
    ).fetchone()
    if saved is None or tuple(saved) != values:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "外设录音的原授权无法核对")


def consent_store_exists(conn: sqlite3.Connection) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_device_capture_consents'"
        ).fetchone()
        is not None
    )


def discard_withdrawn(conn: sqlite3.Connection, child_id: str, guardian_id: str, consent_id: str) -> None:
    if not consent_store_exists(conn):
        return
    conn.execute(
        "UPDATE product_device_captures SET discarded=1,revision=revision+1,"
        "state=CASE WHEN state='reserved' AND start_at IS NULL THEN 'cancelled' ELSE state END,"
        "connection=CASE WHEN state='reserved' AND start_at IS NULL THEN 'unknown' ELSE connection END "
        "WHERE child_id=? AND discarded=0 AND capture_id IN ("
        "SELECT capture_id FROM product_device_capture_consents WHERE guardian_id=? AND consent_id=?)",
        (child_id, guardian_id, consent_id),
    )


def bind_legacy_guardian_captures(
    conn: sqlite3.Connection,
    settings: "ProductSettings",
    guardian: "IdentityView",
    child_id: str,
    consent_id: str,
    now: datetime,
) -> None:
    from shenban.product.child_workspace.access import guardian_authority
    from shenban.product.recording_uploads.authority import binding

    if not consent_store_exists(conn):
        return
    rows = conn.execute(
        "SELECT r.capture_id,r.session_id,r.authority_digest FROM product_device_captures r "
        "LEFT JOIN product_device_capture_consents a USING(capture_id) "
        "WHERE r.actor_id=? AND r.child_id=? AND a.capture_id IS NULL AND r.state NOT IN ('rejected','cancelled')",
        (guardian.user_id, child_id),
    ).fetchall()
    if not rows:
        return
    try:
        authority = guardian_authority(conn, settings, guardian, child_id, guardian.user_id, now)
    except ProductError:
        return
    if authority.consent_id != consent_id:
        return
    for capture, session_id, digest in rows:
        try:
            identifier = UUID(capture)
            scope = binding(conn, guardian, session_id, authority, "service", now)
        except (ProductError, ValueError):
            continue
        if secret_digest(scope.model_dump_json()) == digest:
            bind_consent(conn, identifier, scope)


def initialize(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    if (
        conn.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_child_sessions'").fetchone()
        is None
    ):
        return
    conn.execute(
        "INSERT INTO product_device_capture_consents (capture_id,consent_id,guardian_id,family_id,data_origin) "
        "SELECT r.capture_id,s.consent_id,s.guardian_id,s.family_id,s.data_origin FROM product_device_captures r "
        "JOIN product_child_sessions s ON s.session_id=r.session_id AND s.actor_id=r.actor_id "
        "AND s.child_id=r.child_id JOIN product_consents c ON c.consent_id=s.consent_id AND c.child_id=s.child_id "
        "AND c.guardian_id=s.guardian_id AND c.data_origin=s.data_origin AND c.purpose='service' "
        "JOIN product_children child ON child.child_id=s.child_id AND child.owner_family_id=s.family_id "
        "AND child.data_origin=s.data_origin WHERE 1 ON CONFLICT(capture_id) DO NOTHING"
    )
    withdrawn = conn.execute(
        "SELECT DISTINCT r.child_id,a.guardian_id,a.consent_id FROM product_device_capture_consents a "
        "JOIN product_device_captures r USING(capture_id) JOIN product_consents c ON c.consent_id=a.consent_id "
        "AND c.child_id=r.child_id AND c.guardian_id=a.guardian_id AND c.data_origin=a.data_origin "
        "WHERE r.discarded=0 AND c.purpose='service' AND c.revoked_at IS NOT NULL"
    ).fetchall()
    for child_id, guardian_id, consent_id in withdrawn:
        discard_withdrawn(conn, child_id, guardian_id, consent_id)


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


def expire_reservations(conn: sqlite3.Connection, binding: UUID, now: datetime) -> None:
    conn.execute(
        "UPDATE product_device_captures SET state='cancelled',discarded=1,connection='unknown',revision=revision+1 "
        "WHERE binding_id=? AND state='reserved' AND start_at IS NULL AND reserved_until<=?",
        (str(binding), now.timestamp()),
    )


def transferred(conn: sqlite3.Connection, capture: sqlite3.Row, audio: WavManifest) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM recording_uploads u WHERE u.creation_key=? AND u.child_id=? AND u.actor_id=? "
            "AND u.permit_id=? AND json_extract(u.binding_json,'$.session_id')=? "
            "AND json_extract(u.request_json,'$.purpose')='service' AND json_extract(u.request_json,'$.sha256')=? "
            "AND json_extract(u.request_json,'$.byte_size')=? "
            "AND json_extract(u.request_json,'$.expected_duration_ms')=? "
            "AND (EXISTS (SELECT 1 FROM recording_upload_objects o WHERE o.upload_id=u.upload_id) "
            "OR EXISTS (SELECT 1 FROM recording_processing_jobs j WHERE j.upload_id=u.upload_id))",
            (
                secret_digest(capture["capture_id"]),
                capture["child_id"],
                capture["actor_id"],
                capture["permit_id"],
                capture["session_id"],
                audio.sha256,
                audio.byte_size,
                audio.duration_ms,
            ),
        ).fetchone()
        is not None
    )


def occupied(
    conn: sqlite3.Connection,
    device_id: UUID,
    now: datetime,
    *,
    binding_id: UUID | None = None,
    except_capture: UUID | None = None,
) -> sqlite3.Row | None:
    if (
        conn.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='product_device_captures'").fetchone()
        is None
    ):
        return None
    binding = str(binding_id) if binding_id is not None else None
    excluded = str(except_capture) if except_capture is not None else None
    timestamp = now.timestamp()
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    rows = cursor.execute(
        "SELECT * FROM product_device_captures WHERE device_id=? AND (? IS NULL OR binding_id=?) "
        "AND (? IS NULL OR capture_id<>?) AND (state IN ('starting','recording','stopping','unknown') "
        "OR (state='reserved' AND (start_at IS NOT NULL OR reserved_until>?)) "
        "OR (state='stopped' AND discarded=0 AND audio_valid_until>? "
        "AND EXISTS (SELECT 1 FROM identity_sessions s WHERE s.session_id=product_device_captures.session_id "
        "AND s.user_id=product_device_captures.actor_id AND s.revoked_at IS NULL AND s.expires_at>?) "
        "AND EXISTS (SELECT 1 FROM recording_test_capture_permits p "
        "WHERE p.permit_id=product_device_captures.permit_id AND p.revoked_at IS NULL AND p.valid_until>?))) "
        "ORDER BY (state='stopped'), (state='reserved'), reserved_until DESC, capture_id",
        (str(device_id), binding, binding, excluded, excluded, timestamp, timestamp, timestamp, timestamp),
    )
    for row in rows:
        if row["state"] != "stopped":
            return row
        receipt = saved_receipt(row)
        if receipt and receipt.audio and receipt.audio.expires_at > now and not transferred(conn, row, receipt.audio):
            return row
    return None


def require_idle(
    conn: sqlite3.Connection, device_id: UUID, now: datetime, *, except_capture: UUID | None = None
) -> None:
    if occupied(conn, device_id, now, except_capture=except_capture) is not None:
        raise ProductError(409, "DEVICE_CAPTURE_BUSY", "请先核对停录回执或处理本设备待提交的录音")


def view(row: sqlite3.Row, now: datetime, *, include_audio: bool) -> CaptureView:
    capture = UUID(row["capture_id"])
    receipt = saved_receipt(row)
    deadline = instant(row["capture_deadline"]) if row["capture_deadline"] is not None else None
    state = row["state"]
    connection = row["connection"]
    if deadline is not None and now >= deadline and state in ("starting", "recording", "stopping"):
        state, connection = "unknown", "unknown"
    if state == "reserved" and row["start_at"] is None and now.timestamp() >= row["reserved_until"]:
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
