import sqlite3
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from shenban.product.devices.bindings import DeviceMediaConfirmation
from shenban.product.devices.media.playback import Action
from shenban.product.devices.models import Connection
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.playback.device import CommandState, Delivery, DevicePlaybackView
from shenban.product.expression_sessions.playback.models import PlaybackAttempt

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_device_playbacks (
    playback_id TEXT PRIMARY KEY,
    binding_id TEXT NOT NULL,
    device_id TEXT NOT NULL,
    active INTEGER NOT NULL,
    start_dispatched INTEGER NOT NULL DEFAULT 0,
    interrupted INTEGER NOT NULL DEFAULT 0,
    expires_at REAL NOT NULL,
    delivery TEXT NOT NULL,
    connection TEXT NOT NULL,
    command_id TEXT,
    sequence INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS product_device_playbacks_current
ON product_device_playbacks(binding_id) WHERE active=1;
CREATE INDEX IF NOT EXISTS product_device_playbacks_device_active
ON product_device_playbacks(device_id) WHERE active=1;
CREATE TABLE IF NOT EXISTS product_device_playback_commands (
    playback_id TEXT NOT NULL,
    command_id TEXT NOT NULL,
    action TEXT NOT NULL,
    expected_revision INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    state TEXT NOT NULL,
    request_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    dispatched_at REAL,
    valid_until REAL,
    PRIMARY KEY(playback_id,command_id)
);
CREATE TABLE IF NOT EXISTS product_device_playback_receipts (
    playback_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    binding_id TEXT NOT NULL,
    protocol_version TEXT NOT NULL,
    receipt_ref TEXT NOT NULL,
    observed_at REAL NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(playback_id,event_id),
    UNIQUE(binding_id,receipt_ref)
);
"""


@dataclass(frozen=True)
class Transfer:
    playback_id: UUID
    binding_id: UUID
    device_id: UUID
    active: bool
    start_dispatched: bool
    interrupted: bool
    expires_at: float
    delivery: Delivery
    connection: Connection
    command_id: UUID | None
    sequence: int


@dataclass(frozen=True)
class Command:
    command_id: UUID
    action: Action
    expected_revision: int
    sequence: int
    state: CommandState
    request_id: str
    created_at: float
    dispatched_at: float | None
    valid_until: float | None


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前会话的外接播报请求。")


def transfer(connection: sqlite3.Connection, identifier: UUID) -> Transfer:
    row = connection.execute(
        "SELECT * FROM product_device_playbacks WHERE playback_id=?", (str(identifier),)
    ).fetchone()
    if row is None:
        raise missing()
    return Transfer(
        UUID(row["playback_id"]),
        UUID(row["binding_id"]),
        UUID(row["device_id"]),
        bool(row["active"]),
        bool(row["start_dispatched"]),
        bool(row["interrupted"]),
        row["expires_at"],
        row["delivery"],
        row["connection"],
        UUID(row["command_id"]) if row["command_id"] else None,
        row["sequence"],
    )


def command(connection: sqlite3.Connection, playback: UUID, identifier: UUID | None) -> Command | None:
    if identifier is None:
        return None
    row = connection.execute(
        "SELECT * FROM product_device_playback_commands WHERE playback_id=? AND command_id=?",
        (str(playback), str(identifier)),
    ).fetchone()
    if row is None:
        return None
    return Command(
        UUID(row["command_id"]),
        row["action"],
        row["expected_revision"],
        row["sequence"],
        row["state"],
        row["request_id"],
        row["created_at"],
        row["dispatched_at"],
        row["valid_until"],
    )


def set_delivery(
    connection: sqlite3.Connection,
    current: Transfer,
    delivery: Delivery,
    *,
    observed: Connection | None = None,
    active: bool | None = None,
) -> None:
    connection.execute(
        "UPDATE product_device_playbacks SET delivery=?,connection=?,active=?,interrupted=? WHERE playback_id=?",
        (
            delivery,
            observed if observed is not None else current.connection,
            int(current.active if active is None else active),
            int(current.interrupted or observed == "disconnected"),
            str(current.playback_id),
        ),
    )


def set_command(connection: sqlite3.Connection, run: Transfer, item: Command, state: CommandState) -> None:
    connection.execute(
        "UPDATE product_device_playback_commands SET state=? WHERE playback_id=? AND command_id=?",
        (state, str(run.playback_id), str(item.command_id)),
    )


def save_receipt(connection: sqlite3.Connection, proof: DeviceMediaConfirmation, revision: int) -> None:
    connection.execute(
        "INSERT INTO product_device_playback_receipts VALUES (?,?,?,?,?,?,?)",
        (
            str(proof.event.resource_id),
            str(proof.event.event_id),
            str(proof.binding_id),
            proof.protocol_version,
            proof.event.receipt_ref,
            proof.observed_at.timestamp(),
            revision,
        ),
    )


def expire_reservations(connection: sqlite3.Connection, binding: UUID, now: float) -> None:
    connection.execute(
        "UPDATE product_device_playbacks SET delivery='cancelled',active=0 "
        "WHERE binding_id=? AND active=1 AND start_dispatched=0 AND expires_at<=?",
        (str(binding), now),
    )


def require_idle(connection: sqlite3.Connection, device_id: UUID, now: datetime) -> None:
    if (
        connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_device_playbacks'"
        ).fetchone()
        is None
    ):
        return
    occupied = connection.execute(
        "SELECT 1 FROM product_device_playbacks WHERE device_id=? AND active=1 "
        "AND (start_dispatched=1 OR expires_at>?) LIMIT 1",
        (str(device_id), now.timestamp()),
    ).fetchone()
    if occupied is not None:
        raise ProductError(409, "DEVICE_OPERATION_IN_PROGRESS", "外设正在处理播报，请先停止或核对播报回执")


def view(connection: sqlite3.Connection, attempt: PlaybackAttempt) -> DevicePlaybackView:
    run = transfer(connection, attempt.playback_id)
    latest = command(connection, run.playback_id, run.command_id)
    return DevicePlaybackView.model_validate(
        {
            **attempt.model_dump(),
            "delivery": run.delivery,
            "connection": run.connection,
            "command_id": run.command_id,
            "command_action": latest.action if latest else None,
            "command_state": latest.state if latest else None,
        }
    )
