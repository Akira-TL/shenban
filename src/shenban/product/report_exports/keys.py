import sqlite3
from typing import Literal
from uuid import UUID

from shenban.product.errors import ProductError


def reject_other_export_key(
    conn: sqlite3.Connection,
    table: Literal["product_expression_exports", "product_report_exports", "product_organization_metric_exports"],
    requester: str,
    operation: UUID,
) -> None:
    if conn.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone() is None:
        return
    used = conn.execute(
        f"SELECT 1 FROM main.{table} WHERE requester_id=? AND operation_id=?", (requester, str(operation))
    ).fetchone()
    if used is not None:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于不同的导出申请。")
