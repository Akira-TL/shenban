import sqlite3
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt

from shenban.product.devices.models import FirmwareApproval, Opaque, OperationView, Revision
from shenban.product.devices.store import BindingRecord, binding_claimed, busy, mismatch, missing
from shenban.product.errors import ApiModel

ActionKind = Literal["command", "unbind", "upgrade", "recover"]
FINISHED = frozenset(("acknowledged", "read_back", "failed", "succeeded", "recovered"))


class ActionDetails(ApiModel):
    submitted_at: AwareDatetime
    unbind_binding_revision: Revision | None = Field(default=None, exclude_if=lambda value: value is None)
    unbind_lease_until: AwareDatetime | None = Field(default=None, exclude_if=lambda value: value is None)
    expected_device_revision: Revision | None = None
    desired_value: StrictInt | StrictBool | None = None
    original_version_id: Opaque | None = None
    firmware: FirmwareApproval | None = None
    upgrade_job_id: UUID | None = None


@dataclass(frozen=True)
class ActionRecord:
    view: OperationView
    binding_id: UUID
    actor_id: str
    revision: int
    key_digest: str
    request_digest: str
    details: ActionDetails


def _action(row: sqlite3.Row) -> ActionRecord:
    return ActionRecord(
        OperationView.model_validate_json(row["view_json"]),
        UUID(row["binding_id"]),
        row["actor_id"],
        row["revision"],
        row["key_digest"],
        row["request_digest"],
        ActionDetails.model_validate_json(row["details_json"]),
    )


def action(conn: sqlite3.Connection, operation_id: UUID) -> ActionRecord | None:
    row = conn.execute(
        "SELECT * FROM product_device_operations WHERE operation_id = ?", (str(operation_id),)
    ).fetchone()
    return _action(row) if row is not None else None


def require_action(conn: sqlite3.Connection, binding_id: UUID, operation_id: UUID, kind: ActionKind) -> ActionRecord:
    value = action(conn, operation_id)
    if value is None or value.binding_id != binding_id or value.view.kind != kind:
        raise missing()
    return value


def in_progress(conn: sqlite3.Connection, binding_id: UUID) -> ActionRecord | None:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT * FROM product_device_operations WHERE binding_id = ? "
        "AND status IN ('queued','sent','unknown','updating','verifying','recovery_required','recovering') "
        "ORDER BY (status = 'recovery_required'), operation_id LIMIT 1",
        (str(binding_id),),
    ).fetchone()
    return _action(row) if row is not None else None


def latest_action(conn: sqlite3.Connection, binding_id: UUID) -> ActionRecord | None:
    row = conn.execute(
        "SELECT * FROM product_device_operations WHERE binding_id = ? ORDER BY rowid DESC LIMIT 1", (str(binding_id),)
    ).fetchone()
    return _action(row) if row is not None else None


def ensure_idle(conn: sqlite3.Connection, record: BindingRecord) -> None:
    if (
        record.view.status != "bound"
        or binding_claimed(conn, record.view.device_id)
        or in_progress(conn, record.view.binding_id) is not None
    ):
        raise busy()


def previous_action(
    conn: sqlite3.Connection,
    binding_id: UUID,
    actor_id: str,
    kind: ActionKind,
    key_digest: str,
    request_digest: str,
    operation_id: UUID | None = None,
) -> ActionRecord | None:
    row = conn.execute(
        "SELECT * FROM product_device_operations WHERE actor_id = ? AND binding_id = ? AND kind = ? AND key_digest = ?",
        (actor_id, str(binding_id), kind, key_digest),
    ).fetchone()
    existing = _action(row) if row is not None else action(conn, operation_id) if operation_id is not None else None
    if existing is None:
        return None
    if (existing.binding_id, existing.actor_id, existing.view.kind, existing.request_digest) != (
        binding_id,
        actor_id,
        kind,
        request_digest,
    ):
        raise mismatch()
    return existing


def save_action(
    conn: sqlite3.Connection,
    record: BindingRecord,
    actor_id: str,
    view: OperationView,
    details: ActionDetails,
    key_digest: str,
    request_digest: str,
) -> ActionRecord:
    conn.execute(
        "INSERT INTO product_device_operations (operation_id, binding_id, actor_id, kind, key_digest, request_digest, "
        "status, details_json, view_json) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            str(view.operation_id),
            str(record.view.binding_id),
            actor_id,
            view.kind,
            key_digest,
            request_digest,
            view.status,
            details.model_dump_json(by_alias=True),
            view.model_dump_json(by_alias=True),
        ),
    )
    return ActionRecord(view, record.view.binding_id, actor_id, 1, key_digest, request_digest, details)


def update_action(conn: sqlite3.Connection, before: ActionRecord, view: OperationView) -> ActionRecord:
    conn.execute(
        "UPDATE product_device_operations SET status = ?, view_json = ?, revision = revision + 1 "
        "WHERE operation_id = ? AND revision = ?",
        (view.status, view.model_dump_json(by_alias=True), str(view.operation_id), before.revision),
    )
    return require_action(conn, before.binding_id, view.operation_id, view.kind)
