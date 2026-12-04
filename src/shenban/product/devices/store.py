import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import ProductSettings, connect
from shenban.product.devices.adapter import DeviceTarget
from shenban.product.devices.models import Binding, Telemetry
from shenban.product.errors import ProductError


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "当前会话找不到该设备或操作")


def busy() -> ProductError:
    return ProductError(409, "DEVICE_OPERATION_IN_PROGRESS", "请先核对设备正在执行的操作")


def mismatch() -> ProductError:
    return ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的设备操作")


def conflict(revision: int) -> ProductError:
    return ProductError(409, "REVISION_CONFLICT", "设备版本已有变化，请重新读取", current_revision=revision)


@contextmanager
def transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
    except sqlite3.Error:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "设备资料暂时无法读取或保存", retryable=True) from None


@dataclass(frozen=True)
class BindingRecord:
    view: Binding
    telemetry: Telemetry | None
    adapter_ref: str | None = field(repr=False)

    def target(self) -> DeviceTarget:
        if self.adapter_ref is None:
            raise missing()
        return DeviceTarget(
            binding_id=self.view.binding_id,
            device_id=self.view.device_id,
            protocol_version=self.view.protocol_version,
            adapter_ref=self.adapter_ref,
        )


def _binding(row: sqlite3.Row) -> BindingRecord:
    value = Binding.model_validate_json(row["binding_json"])
    telemetry = Telemetry.model_validate_json(row["telemetry_json"]) if row["telemetry_json"] is not None else None
    return BindingRecord(value, telemetry, row["adapter_ref"])


def find_binding(conn: sqlite3.Connection, binding_id: UUID) -> BindingRecord | None:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute("SELECT * FROM product_device_bindings WHERE binding_id = ?", (str(binding_id),)).fetchone()
    return _binding(row) if row is not None else None


def binding(conn: sqlite3.Connection, binding_id: UUID) -> BindingRecord:
    record = find_binding(conn, binding_id)
    if record is None:
        raise missing()
    return record


def active_binding(conn: sqlite3.Connection, device_id: UUID) -> BindingRecord | None:
    row = conn.execute(
        "SELECT * FROM product_device_bindings WHERE device_id = ? AND status != 'unbound'", (str(device_id),)
    ).fetchone()
    return _binding(row) if row is not None else None


def child_bindings(conn: sqlite3.Connection, child_id: UUID) -> tuple[Binding, ...]:
    rows = conn.execute(
        "SELECT binding_json FROM product_device_bindings "
        "WHERE child_id = ? AND status != 'unbound' ORDER BY binding_id",
        (str(child_id),),
    )
    return tuple(Binding.model_validate_json(row[0]) for row in rows)


def save_binding(conn: sqlite3.Connection, value: BindingRecord, previous: BindingRecord | None) -> None:
    view = value.view
    serialized = view.model_dump_json(by_alias=True)
    observation = value.telemetry.model_dump_json(by_alias=True) if value.telemetry is not None else None
    if previous is None:
        conn.execute(
            "INSERT INTO product_device_bindings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(view.binding_id),
                str(view.child_id),
                str(view.device_id),
                view.status,
                view.revision,
                value.adapter_ref,
                serialized,
                observation,
            ),
        )
        return
    result = conn.execute(
        "UPDATE product_device_bindings SET status = ?, revision = ?, adapter_ref = ?, binding_json = ?, "
        "telemetry_json = ? WHERE binding_id = ? AND revision = ?",
        (
            view.status,
            view.revision,
            value.adapter_ref,
            serialized,
            observation,
            str(view.binding_id),
            previous.view.revision,
        ),
    )
    if result.rowcount != 1:
        raise conflict(binding(conn, view.binding_id).view.revision)


def audit_device(
    conn: sqlite3.Connection,
    actor_id: str,
    child_id: UUID,
    resource_id: UUID,
    action: str,
    revision: int,
    fields: tuple[str, ...],
    request_id: str,
    now: datetime,
) -> None:
    conn.execute(
        "INSERT INTO product_audit_events (audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, "
        "diff, purpose, request_id, server_time, result) "
        "VALUES (?, ?, NULL, ?, 'device', ?, ?, ?, NULL, ?, ?, 'success')",
        (
            str(uuid4()),
            actor_id,
            str(child_id),
            str(resource_id),
            action,
            AuditDiff(fields=fields, revision=revision).model_dump_json(by_alias=True),
            request_id,
            now.timestamp(),
        ),
    )


def binding_claimed(conn: sqlite3.Connection, device_id: UUID) -> bool:
    return (
        conn.execute("SELECT 1 FROM product_device_binding_claims WHERE device_id = ?", (str(device_id),)).fetchone()
        is not None
    )
