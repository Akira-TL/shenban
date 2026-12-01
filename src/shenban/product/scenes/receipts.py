import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from pydantic import ValidationError

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.scenes.models import SceneReceipt


def previous_receipt(
    connection: sqlite3.Connection, actor_id: UUID, operation_id: UUID, digest: str
) -> SceneReceipt | None:
    row = connection.execute(
        "SELECT command_digest, receipt_json, child_id FROM product_scene_operations "
        "WHERE actor_id = ? AND operation_id = ?",
        (str(actor_id), str(operation_id)),
    ).fetchone()
    if row is None:
        return None
    if str(row[0]) != digest:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作标识已用于不同场景、动作或内容")
    try:
        receipt = SceneReceipt.model_validate_json(str(row[1]))
        if (
            receipt.actor_id != actor_id
            or receipt.operation_id != operation_id
            or str(receipt.result.child_id) != str(row[2])
            or receipt.result.source != "custom"
        ):
            raise ValueError
        return receipt
    except (ValidationError, ValueError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "场景原操作回执无法核对，请稍后重试") from None


def persist_receipt(
    connection: sqlite3.Connection, receipt: SceneReceipt, digest: str, request_id: str, now: datetime
) -> None:
    result = receipt.result
    connection.execute(
        "INSERT INTO product_scene_operations VALUES (?, ?, ?, ?, ?, ?)",
        (
            str(receipt.actor_id),
            str(receipt.operation_id),
            str(result.child_id),
            digest,
            receipt.model_dump_json(by_alias=True),
            now.timestamp(),
        ),
    )
    fields = ("deleted",) if receipt.action == "delete" else ("name", "phrases")
    diff = AuditDiff(fields=fields, revision=result.revision)
    connection.execute(
        "INSERT INTO product_audit_events VALUES (?, ?, NULL, ?, 'scene', ?, ?, ?, 'service', ?, ?, 'success')",
        (
            str(uuid4()),
            str(receipt.actor_id),
            str(result.child_id),
            str(result.scene_id),
            f"scene.{receipt.action}",
            diff.model_dump_json(by_alias=True),
            request_id,
            now.timestamp(),
        ),
    )
